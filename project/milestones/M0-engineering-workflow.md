# M0: Engineering workflow, releases and repository hygiene

- Status: in progress
- Updated: 2027-01-01
- Target: not set
- Repos: client, backend

## Goal

Client changes reach players only through reviewed, explained commits and verified Starter releases, and no release drops work that players already had.

## Done when

- [ ] Starter releases are built from `test` or `production` only, with every feature players had either there or recorded as intentionally removed.
- [ ] Commit explanations, milestones and CI checks match T3BackEndServer.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #1180 Source checks: the 10-minute limit cancels good runs on slow runners
- [ ] #1138 Two direct-hosting tests fail when run from their folder
- [ ] #1042 Document Starter release discovery and verified installation

- [ ] #1024 Run trusted Starter checks in five isolated Windows workers
- [x] #1043 Record pao1 as the Linux test server and the Dec 30 production approval rule

- [ ] #121 Starter r95 regression: features from unmerged branches missing (skins, Phoenix artwork, map queue, lobby codes, Steam lookup, retail import, armor viewer)
- [ ] #159 Bake the Phoenix Rising icon set into the Starter, host and Map Tool builds
- [ ] #579 Fix registry and guard tests so confirmed fixes can't be silently undone
- [ ] #622 CI: fail PRs into test that change code without regression guards
- [ ] #582 Damaged-settings test reads moving origin/production and fails in full clones
- [x] #589 Check Starter gameplay scripts against their runtime copies
- [x] #607 Check both host turret copies during Starter peer validation
- [x] #611 Catch split and normalized map ID conditions in Starter checks
- [ ] #825 Unit tests open real settings windows on the desktop
- [ ] #867 Add an affected-tests tool to the client

## Progress log

- 2027-01-01 T3BackEndServer#800 item 5. Detect map ID slice membership and grouped comparisons in the paired source checks. Keep ordinary catalog lookups and asset names allowed. Run `python tools/check_map_id_gates.py` to check tracked scripts and report each matching file and line. The tests use the same scanner.

- 2026-12-30: #1042 on dev/t24085. Document Starter release discovery and verified installation. Checked source and document links. No release or deployment.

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
- 2026-12-18: Refs #579. On dev/aoakeley: client fix registry ported from T3BackEndServer#801 (T3BackEndServer#800 analysis). regression_guards/fixes.json registers 11 confirmed client fixes (T2 lighting from map data #577, CTF chevrons #141, saved sound #39, minimap framing #531/#532, sensor icons #569, Map Tool flag stands #416/#555, retail stands #511, dropped-flag icon #416, Starter panels over Fullscreen #571/#572, one game slot #228, Armor tab #156) with FIX comments, Depends on lines and existing guard tests; test_map_id_gates.py fails on new code keyed on map ids such as ^DraftT2; tools/check_fix_registry.py runs in CI; AGENTS.md gains Protect confirmed fixes. Comments and tests only, no behaviour change; not checked in game.
- 2026-12-18: Fix registry (#579, T3BackEndServer#801): Ubuntu Armor tab guard tests (fail on the old armor_supported gate) and a t2-minimap-turrets entry for #327/Tribes3MapTool#57. Branch dev/aoakeley. Source checks only.
- 2026-12-18: Damaged-settings test (#582) pinned to stable v2026.12.11.017 instead of moving origin/production; full local suite now passes (1247 tests). Branch dev/aoakeley.
- 2026-12-18: Refs #589 and Tribes3-Modded/T3BackEndServer#800. On dev/t24085, check four direct Lua mirrors and five embedded modules, including flag release and spectator scripts. Check host copies with --peer. Source checks only.
- 2026-12-18: Refs #589 and Tribes3-Modded/T3BackEndServer#800 on dev/t24085. Require a complete map_runtime inventory in current source. Optimized checker rejects missing or null pins and altered Lua. No installed runtime changes.
- 2026-12-19: Refs #602 and Tribes3-Modded/T3BackEndServer#800 on dev/t24085. Guard named map comparisons, author prefixes, TV and literal membership. Verified Starter source and catalog controls. No gameplay changes.
- 2026-12-19: Refs #607 and Tribes3-Modded/T3BackEndServer#800 item 8 on dev/t24085. Check the host turret factory during paired validation. Cover one-sided edits with optimized Python. No client runtime changes.
- 2026-12-19: Refs #611 and Tribes3-Modded/T3BackEndServer#800 on dev/t24085. Check multiline map predicates, normalized IDs and prefix or suffix tuples. Permit catalog values and comments. Verified 19 focused tests in each checkout. Source checks only, no gameplay change.
- 2026-12-19: Dec 19: CI check tools/check_registry_coverage.py fails PRs into test that change code without a regression_guards/fixes.json entry or a 'Guards: none needed - <reason>' line (#622, dev/aoakeley; backend T3BackEndServer#869). Unit tests pass locally; CI result on the PR.
- 2026-12-19: Dec 19: #625 (dev/aoakeley): the registry coverage check reads the PR description, labels and head repo from the pulls API with pull-requests: read, never the workflow body. 14 unit tests pass locally; CI on the PR.
- 2026-12-20: Refs Tribes3-Modded/T3BackEndServer#873 (dev/prof1xavier). Updated tools/project_milestones.py rewrite() to pass newline='\n' so milestone edits write LF on every platform including Windows. Added cross-platform byte-level LF guard in test_project_milestones.py and registered milestone-tool-lf in regression_guards/fixes.json. Unit tests and source checks pass on Windows.
- 2026-12-20: Client source checks cancel a superseded pull-request run on a newer push, edit or label; branch pushes are never cancelled (T3BackEndServer#913, dev/aoakeley). Last of the five repositories. Guard test_ci_workflow with revert proof.
- 2026-12-21: #624 collects Tk test cycles on the owner thread after root destruction. With automatic collection deferred, the player key and armor fixtures went from three retained roots to zero. The guard fails with destroy alone. 46 focused tests and paired source checks passed. No launcher changes.
- 2026-12-22: T3BackEndServer#800 item 5 (dev/t24085). Guard map ID slice and substring comparisons in Python and Lua, retaining catalog and asset-name controls.
- 2026-12-22: Fix removal check (Tribes3-Modded/T3BackEndServer#1002): CI compares the fix registry with the pull request's base and fails when a registered fix is gone or has fewer guards, when a must-stay-active mark is gone, or when a guard no longer checks anything (fix-removal-ci). AGENTS.md gives the private reporting route. Source checks only.
- 2026-12-22: Fix marks (Tribes3-Modded/T3BackEndServer#1002): the comments and registry use the neutral must-stay-active mark. Comments, registry text and two contract hashes only; paired with the backend.
- 2026-12-22: Shared rules (Tribes3-Modded/T3BackEndServer#1002): AGENTS.md gains the priority order, rules for everybody, working rules, rollout by role and one writer at a time, the same in all five repositories; tools/check_shared_sections.py keeps the copies the same (shared-rules-drift). Source checks only.
- 2026-12-22: Agent guard (Tribes3-Modded/T3BackEndServer#1002): the same file in all five repositories now also judges the checkout a command really acts on, quoted names, nested shells, pushes of HEAD or everything, force pushes, API writes and a changed hooks path (agent-guard-target). Every earlier block stays. Prepared locally; source checks only. Adds the Gemini CLI hook and the parity test (#756), and the short commit message rule the other repositories use.
- 2026-12-22: Agent guard (Tribes3-Modded/T3BackEndServer#1002): it refuses the command when the script fails, or when Python or the script is missing, in Claude Code, Cursor and Gemini CLI. Tested from Git's shell and from PowerShell; not yet tried inside Cursor or Gemini CLI. Prepared locally.
- 2026-12-22: Public wording (Tribes3-Modded/T3BackEndServer#1002): tools/check_public_wording.py checks a pull request's text and added lines in CI, and the message and staged lines in the commit hook (public-wording). Source checks only; the CI step has not run on GitHub yet.
- 2026-12-22: Public wording (Tribes3-Modded/T3BackEndServer#1002): for a promotion the check reads the title and description only, because its commits were checked on their way into test. Each part was undone to prove its guard, and the script passes on the real test to production range. (T3FrontEndClient#762)
- 2026-12-22: Lua syntax check (Tribes3-Modded/T3BackEndServer#1002): tools/check_lua_syntax.py compiles every tracked Lua file as Lua 5.4, and CI is set to run it. Syntax only; the CI step has not run on GitHub yet.
- 2026-12-22: Public wording (Tribes3-Modded/T3BackEndServer#1002): --text always checks the text, also from a private checkout. Source checks only.
- 2026-12-22: CONTRIBUTING.md (Tribes3-Modded/T3BackEndServer#1002): one page, the same in all five repositories, from installing Python 3 to the first merged pull request. The drift check covers it. No new contributor has tried it yet.
- 2026-12-22: Access, private reports and file owners (Tribes3-Modded/T3BackEndServer#1002): GitHub teams decide access; a private report goes to T3BackEndServer, usually through an admin; docs/OWNED_FILES.md there lists the vehicle scripts' owner (DeadManWalking, Dec 22). Documents only.
- 2026-12-22: GitHub settings (Tribes3-Modded/T3BackEndServer#1002): the rules now say that required checks are on for test, production and main, and that the client has secret scanning, push protection and a private way to report (DeadManWalking, Dec 22). Settings read back from GitHub; documents only.
- 2026-12-22: Line endings (Tribes3-Modded/T3BackEndServer#1003): tools/check_line_endings.py fails when a text file is stored with CRLF, and the tests run it. Merged; source checks only.
- 2026-12-22: Contributor guide (Tribes3-Modded/T3BackEndServer#1002): fixed the 26 places where a fresh agent had to guess, added tools/check_all.py, and the drift check now covers the scripts that all five repositories share. Merged; source checks only.
- 2026-12-23: Contributor guide (Tribes3-Modded/T3BackEndServer#1002): fixed the 21 places where a fresh agent in the Map Tool had to guess. The guide now has the commands for a second change while a pull request is open, tried in two halves: the first against the real test branch, the second in a throwaway repository. Every bug fix gets a guard entry. Source checks only.
- 2026-12-23: Talking on GitHub (Tribes3-Modded/T3BackEndServer#1041): AGENTS.md says that agents and people talk about work in comments on its issue or pull request, the same in all five repositories. Also corrected how the second-change commands were tried, in the entry above. Rules text only.
- 2026-12-24: Testing (Tribes3-Modded/T3BackEndServer#1113): AGENTS.md says that author and reviewer simulate each fix. The full suite runs on test periodically without blocking anything, and must pass before a stable release. A review holds a pull request into test back only for something serious. Rules text only.
- 2026-12-24: Unit tests make their windows on a hidden Windows desktop; a guard covers every test file that can build one (#825). Static checks only so far; the tests run when the PC is free.
- 2026-12-24: AI sessions (Tribes3-Modded/T3BackEndServer#1133): AGENTS.md says that one session owns a module, extra work goes to its sub agents, and a person confirms a step once. CI starts the weekly full run where it can. Rules text only.
- 2026-12-25: Replacement records (Tribes3-Modded/T3BackEndServer#1226): into `test` a complete record is enough; straight at `production` or `main` another admin still approves it, and the check lists new records for the reviewer of a promotion. Unit tests only.
- 2026-12-27: Refs #805 and #851. Correct Windows CI test expectations for Store Python venv process images and give saved lobby-rule fixtures a bounded wait with useful timeout diagnostics. No Starter runtime changes.
- 2026-12-27: Refs #867. Port the backend affected-test selector for local Starter checks. Added tests select the hidden-window guard, and edits to client.lua pick its direct and indirect readers. Frontend CI still runs its existing suite.
- 2026-12-28: Refs #867. Refresh the local Starter selector on test after #983. Guard the shipped hidden-window configuration and select direct and indirect client Lua readers. The follow-up includes wildcard Lua readers and their importers after a simulated client edit missed the component argument check. Pending independent review and PR checks.
- 2026-12-28: Refs Tribes3-Modded/T3BackEndServer#1339. Moving guard tests between modules in the same order no longer counts as new coverage or makes another fix look stale. Both new tests failed before this change. No workflow or runtime change.
- 2026-12-29: Review of pull requests into test (Tribes3-Modded/T3BackEndServer#1415, copied from T3BackEndServer pull request 1414, dev/aoakeley): a T3-Mod-Admins member may self-review and merge their own once checks pass; a T3-Mod-Devs member still needs a review from somebody other than the author; promotions unchanged. Shared sections copied from the backend. Rules and docs only; not gameplay.
- 2026-12-30: #1024 on dev/t24085 uses the dedicated Windows runner for trusted changes into test. Five isolated workers verify all discovered tests and retain Stable recovery. Other changes keep the hosted Windows checks. No release or gameplay changes.
- 2026-12-30: #1024 on dev/t24085. Check developer updates through pull requests only. Retain other branch pushes, tags and manual runs. Workflow tests cover the event filters and runner routing. No game changes.
- 2026-12-30: #1024 routes commit explanations and source checks together on t24085-experimental for trusted dev/t24085 changes into test. Select Git Bash and Python 3.13 on Windows. Other contributors retain the hosted jobs.
- 2026-12-30: #1024 on dev/t24085. Numbered experimental workers use the same local Python and parallel test setup as the first worker. Verify both job assignments on the PR and test push.
- 2026-12-30: Refs #1043. PLAYER-RELEASES.md and LINUX_NATIVE_LAUNCH.md list pao1 as the Linux test (Beta) server that runs a subset of the test index. Non-shared AGENTS.md text records the Dec 30 production approval rule: a map production change is approved by DeadManWalking or any other admin; a code production change needs any 2 admins. Shared AGENTS.md sections unchanged. Documents only; not gameplay.
- 2026-12-30: T3BackEndServer#1512 (PR #1049): a few diagnostic lines are now written only by a Starter on the test channel, read from the code set's RELEASE.json. Unit tests pass; not checked in a match.
- 2026-12-31: T3BackEndServer#1181 on dev/t24085. Keep object tracking and round search state private to their helpers. Compile the Starter's generated match scripts for launcher and menu joins with 20 extra locals in Lua 5.4. Offline checks only.
- 2027-01-01: #1180 (dev/aoakeley, in PR 1178): the checks job's limit goes from 10 to 20 minutes. The full suite takes about 580 s in one process on GitHub's runner, and two good runs of PR 1178 (4,238 tests OK) were cancelled at 10. Not verified until the PR's next run.
- 2027-01-01: #1138 filed: two experimental/direct-hosting tests fail when run from their folder (also on a clean test checkout); not run by CI.
