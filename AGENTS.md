# Engineering workflow

This is the working source repository for the TRIBES 3 frontend client. The five Tribes3-Modded repositories are [T3BackEndServer](https://github.com/Tribes3-Modded/T3BackEndServer), [T3FrontEndClient](https://github.com/Tribes3-Modded/T3FrontEndClient), [Tribes3MapTool](https://github.com/Tribes3-Modded/Tribes3MapTool), [T3DevKit](https://github.com/Tribes3-Modded/T3DevKit) and [T3ServerGroup](https://github.com/Tribes3-Modded/T3ServerGroup).

Edit this checkout for new work. Legacy research directories and installed packages are reference/deployment inputs, not the development source. Work on your `dev/<github-login>` branch (see "Shared branches are protected"). Preserve source provenance and native process/Job ownership.

<!-- shared: start priority-order -->
## Priority order

The architect's (DeadManWalking's) order for all work (Dec 22): "first agnostic, then no work arounds, then fix bugs. fix exploits is #1 at all times." It applies to every tool and person, and this section is the same in all five repositories.

1. **Exploits come first, at all times.** An open exploit goes ahead of everything else. Report one as soon as you find it.
2. **Agnostic code.** No map or game id decides behaviour. A difference between maps or games is data or a setting that any map or game can use.
3. **No workarounds.** Find and fix the root cause. Don't patch one map or one case, or hide a symptom.
4. **Then bugs.**

**Bugs in the source games:** conversion is 1:1 with the source game. When the source game itself has a clear bug, don't copy it or fix it on your own: put it to the architect (DeadManWalking) with a recommendation. A fix they approve is recorded as a deliberate difference in the backend's `docs/GAME_PRESETS.md`.
<!-- shared: end -->

<!-- shared: start rules-for-everybody -->
## Rules for everybody go in AGENTS.md

When someone with the authority to set rules (the architect or the owner, see "People" in T3BackEndServer's `docs/hosting/LANDSCAPE.md`) gives a rule that applies to everybody, the agent that receives it gets it into the shared `AGENTS.md`. The rule never stays only in private memory, a chat or one harness's file. This binds every agent in every tool: main sessions, side sessions, subagents and any harness added later. This section is the same in all five repositories.

1. **Land it in the same piece of work.** Open or update an issue and add the rule by pull request, in every repository it applies to. Long detail goes in a doc that `AGENTS.md` links to. If you don't hold the branch, report the rule to whoever coordinates the work; they make sure it lands.
2. **Private memory points, it doesn't hold.** It may keep personal preferences and details of one computer. For a shared rule it keeps only a pointer to the `AGENTS.md` section.
3. **Brief from the file.** Whoever briefs another agent points it at `AGENTS.md`, so the brief is never the only place a rule exists.
4. **Name a role, not a person,** when a rule says who approves or does something. LANDSCAPE.md says who holds each role.
5. **What is checked.** CI in each repository fails when a shared section differs from the recorded text. No machine can tell that a rule was given in a chat or kept in private memory, so rules 1 to 3 rest on every agent and on review.
<!-- shared: end -->

<!-- shared: start working-rules -->
## Working rules

These bind everyone who changes this repository: people and AI tools. "Blocked" says what to do when you can't follow a rule.

1. **Every code change has an issue and a pull request.** Before you start, find the issue or open one in the repository whose files change, and rate its impact. Don't ask whether to open it. `CONTRIBUTING.md` step 6 has the commands. Blocked (no access to issues): ask a `T3-Mod-Admins` member to open it, and don't start until it exists.
2. **Test what you changed.** Before you push, run the test files for the modules you changed, `python tools/check_fix_registry.py` and the guards of any fix you touched. Don't run the full suite for each pull request. CI runs tests too, but not the same ones in every repository: "Checks" says what it runs here. Name failures that were there before you; don't rerun them to prove it. Blocked (an import error): turn on the virtual environment from `CONTRIBUTING.md` step 4 and run again; it isn't a test failure. Blocked (a test needs a game install you don't have): name the test in the pull request.
3. **Test each change itself; run the full suite for a stable release.** Changes go to `test` for testers to play, not to pass a full regression run.

   | When | What it needs |
   |---|---|
   | **Every change into `test`** | A simulation of the fix, its own tests, the guards it touches, the required checks and the review in "Working rules" 4. This takes minutes. |
   | **The `test` branch, weekly** | The full suite, started by CI where it can, otherwise by whoever coordinates the work. It blocks nothing. Each new failure becomes an issue for the author of the change. |
   | **A stable release** | The full suite passes on the exact commits, with known failures listed with their issues, and the release was played on the test servers. |

   - **Simulate the fix:** author and reviewer each walk through every step failing, every way in and out, and the real log of the reported case. Fix and guard what that finds in the same pull request.
   - **Every bug a tester finds** gets one guard with its fix. A fix that must always stay active needs two ("Protect confirmed fixes").
   - Blocked (the full suite fails before a stable release, and no issue lists the failure): fix the change or take it out; don't build the release.
4. **Review it, read the checks, then merge.** For a pull request into `test`, a `T3-Mod-Admins` member may review and merge their own once every check has passed. A `T3-Mod-Devs` member still needs one review from somebody other than the author; another agent session counts, and posts its result on the pull request. An agent session working for a `T3-Mod-Admins` member under that member's login is covered by the admin allowance. A review holds the pull request back only for something that breaks a match, opens an exploit, exposes private data or loses data. Anything else becomes an issue. Whoever merges opens the check results first and merges in a separate step, only when every check passed. Never chain a merge behind another command. A check that fails within seconds and ran no steps is a CI problem, not your code. Blocked (nobody to review it): ask a `T3-Mod-Admins` member. Blocked (a check can't run): ask one too; never merge on "it passed on my computer".
5. **Everything runs from git.** No step may need a script, file or note that exists on one computer. The only exceptions are the original game installs and operator secrets. Blocked (you find such a step): open an issue and commit the missing piece first.
6. **List before you delete.** Whoever deletes files names each item first and waits for a yes from their owner. Never delete "everything except". Blocked (nobody knows what it is): keep it.
7. **Keep searches narrow.** Use known paths or ask where files are. Don't crawl whole drives. Reading every source map needs an OK from the architect first.
8. **Share the computer.** Before a native match or editor run, ask whoever uses that computer, say how many runs you need, and take the resource gate. A yes covers that number of runs and no more. Keep each run short, close only what you started, and release the gate. Blocked (the gate is held): wait or ask its holder; never remove someone else's lock.
9. **Ask the source, not a person.** When the source game's scripts, code or data can answer a question, read them and cite where. Someone's memory is a lead to check, not a value. Blocked (the source disagrees with what someone remembers): report both, with the evidence.
10. **Tell a file's owner first.** `docs/OWNED_FILES.md` in T3BackEndServer lists files that one developer is actively working on. Before you push a change to one, post the diff on the issue named there. Blocked (no answer): ask a `T3-Mod-Admins` member; don't push over the owner's work.
11. **Report exploits and leaks privately,** by the route in "Report exploits privately". Never describe one in T3FrontEndClient, a public release note or a public chat before the fix is on production. Blocked (the route doesn't answer): tell another `T3-Mod-Admins` member.
12. **Keep private data out.** Before you commit or post, check for passwords, tokens, keys, IP addresses, email addresses, player details and home folder paths. If a secret was pushed, tell a `T3-Mod-Admins` member at once so it is replaced; deleting the commit isn't enough. In T3FrontEndClient, GitHub also refuses a push that holds a secret it recognises. Take the secret out; never choose GitHub's option to push it anyway.
13. **A block is an answer.** When a ruleset, hook, guard or check refuses you, stop, read its reason and fix the cause. Never go around it with another command, another tool, the web editor, the API or an admin override. If the check is wrong, open an issue about the check.
14. **Change a shared file in all five repositories.** `CONTRIBUTING.md`, the sections marked as shared in this file and the scripts listed in `tools/check_shared_sections.py` are the same everywhere. Use one issue and one pull request per repository, linked to each other, and run `python tools/check_shared_sections.py --write` in each. CI fails when a shared file no longer matches its record. Blocked (no access to one of them): say so on the issue, and an admin does it.
15. **Close an issue when its result is confirmed.** A tool or a document: once it is in `test` and somebody has used it there. Anything that runs on a server or in the game: after it is deployed and confirmed live. An AI tool closes or retitles an issue only when its person asks.
<!-- shared: end -->

<!-- shared: start shared-branches -->
## Shared branches are protected

Every Tribes3-Modded repository (T3BackEndServer, T3FrontEndClient, Tribes3MapTool, T3DevKit and T3ServerGroup) has three shared branches: `test`, `production` and `main`. Nobody commits or pushes directly to any of them: not agents, not people, not org owners. Changes move only by pull request, in this order. This applies to every harness (Claude Code, Cursor, Grok, Codex, Copilot, Gemini and others) and has been in effect since Nov 29 (T3BackEndServer#177). This section is the same in all five repositories.

| Pull request | Who approves and merges | Deploys to |
|---|---|---|
| `dev/<github-login>` → `test` | A `T3-Mod-Admins` member may review and merge their own once the checks pass. A `T3-Mod-Devs` member needs one review from somebody other than the author ("Working rules" 4). The author may merge. | Every test server |
| `test` → `production` | A `T3-Mod-Admins` member other than the author approves, and a `T3-Mod-Admins` member merges. Nobody approves or merges their own, except in T3DevKit, where a `T3-Mod-Admins` member may approve and merge their own. | Every production server |
| `production` → `main` | Same as `test` → `production`. | Nothing. `main` is the archive and rollback point of each stable release and is never built from (see "Releases"). |

1. Commit on your `dev/<github-login>` branch and push it. With Write access, push the branch to the repository. With Read access, push the same branch name to your fork. In the four private repositories, GitHub is set to run no checks on a pull request from a fork, so ask an admin before you start there. The organization's GitHub teams (`T3-Mod-Admins`, `T3-Mod-Devs`) decide who has which; an admin puts a new developer in the right team.
2. Open a pull request into `test`. Promote to `production`, then to `main`, with the pull requests above.
3. Merge with a merge commit; never squash or rebase. A squash leaves the developer branch's commits off `test`, so they come back in that branch's next pull request and fail the milestone check.
4. Never push to `test`, `production` or `main` (`git push origin test`, `HEAD:production`, `+x:main`, or a bare `git push` while one is checked out). Never commit while one is checked out, never write to one through the GitHub API or web editor, and never reset or force-push a branch.

How it is enforced:
- **GitHub rulesets**, with no bypass, enforce this in every repository. Shared branches change only by pull request, and no branch can be deleted.
- **Required checks:** GitHub merges into `test`, `production` or `main` only when `checks` and `commit-messages` have passed. In Tribes3MapTool, `checks` alone is required; into `test`, it checks the commit messages too.
- **`tools/agent_commit_guard.py`** warns an AI tool before GitHub would refuse it. Claude Code, Cursor and Gemini CLI run it.
- **Everyone else** follows the same rules by instruction. If GitHub refuses a push or merge, stop and report it.
<!-- shared: end -->

<!-- shared: start rollout -->
## Rollout

Changes stop at `test` until they have been deployed and tested on a test server. They are then promoted to `production` and deployed to production servers. Only after a release is running on production does it go to `main`, the archive and rollback point.

Each kind of server runs exactly one branch. T3BackEndServer's [LANDSCAPE.md](https://github.com/Tribes3-Modded/T3BackEndServer/blob/test/docs/hosting/LANDSCAPE.md) lists every server and its kind, so the rules name none.

- **Test servers** run `test`. Every test release goes to every test server, the primary one first. Deploying to a test server needs passing checks but no approval.
- **Production servers** run `production`. Every stable release goes to every production server, with the approval in "Live server approval" (T3BackEndServer's `AGENTS.md`).
- **Promotions go in sprints.** `test` moves to `production` in a planned sprint, not one change at a time. A critical fix is the exception.
- **`main`** is never deployed or built from.
- **Clients follow the server.** Each server announces the release it runs, and the Starter runs the matching client code set (T3BackEndServer#190). Players on a test server get the test client; everyone else gets stable.
- **No server depends on another to run.** A production server never takes packages, player sign-ins, listings or settings from a test server, and no server is a hub for the others (T3BackEndServer#235).
<!-- shared: end -->

## Releases

Releases are built from `test` or `production`, never from `main`. `main` is the archive and rollback point.

- **Test release:** build from `test`, tag that commit `test-vYYYY.MM.DD.NNN` and publish it as a GitHub pre-release.
- **Stable release:** every promotion from `test` to `production` is one. Build from `production`, tag that commit `vYYYY.MM.DD.NNN` and publish it as a GitHub release.
- **Release notes:** list the merged pull requests.
- **Two current releases, always:** each repository offers one test release (pre-release) and one stable release. They may hold the same content.
- **Both clients, always:** every test and stable release ships the Windows and the Linux client. Windows decides whether a client change can merge. Every test release is also deployed to and checked on a Linux test server before it is promoted.
- **A Map Tool change that alters default asset packs isn't rolled out when it merges.** The affected packs are rebuilt from that commit, checked, published and re-pinned in host and client, in the same test release. Steps: T3BackEndServer's `docs/RELEASE_AND_DEPLOY.md`, section 6b.
- **Archive:** after a stable release is running on production, merge `production` into `main` so the archive holds it.
- **Rollback:** redeploy an earlier tagged release. Never reset or force-push a branch.

- **Versions are dates:** `YYYY.MM.DD.NNN`, where NNN is a three-digit, zero-padded count of that day's releases starting at `001` (for example `2026.11.29.001`). The padding keeps tags in order when sorted as text. The tag is `v` plus the version.
- **One version across all five repositories:** a release tags each repository with the same version, even one that didn't change, so the host, client, tools, dev kit and server list always match.
- **Kits are attached to the release:**
  - the **production kit** (client and server) from `production`;
  - the **test kit** (client and server) from `test`, as a pre-release with the same date scheme;
  - the **dev kit** (everything a contributor needs except the Map Tool), from T3DevKit.
- **Version reporting:** how the host and client report and match versions is tracked on T3BackEndServer#190.

## PR branch lifecycle

For a pull request into `test`, follow [CONTRIBUTING.md](CONTRIBUTING.md). Use the [deploy-game-server skill](.claude/skills/deploy-game-server/SKILL.md) to prepare or verify a release.

<!-- shared: start branch-lifecycle -->
### Branches are never deleted

The Nov 25 rollback (T3BackEndServer#168) lost work that lived only on a branch that was later deleted. From Nov 29 no branch is deleted in any Tribes3-Modded repository, by agents or people. This section is the same in all five repositories.

1. **The expected branches** in each repository are `main`, `test`, `production` and one developer branch `dev/<github-login>` per contributor with write access (lowercase login). Contributors with read access use the same naming in their own forks. Changes flow between them as described in "Shared branches are protected".
2. **Work on your developer branch.** Don't create issue, feature, chore or maintenance branches, and don't stack PRs. A developer branch carries one review scope at a time. Before reusing it, check that its previous PR reached `test`, then fast-forward or merge current `test` into it. While its pull request is open, make any other change in a detached worktree from `origin/test` and don't push it. `CONTRIBUTING.md`, "A second change while your pull request is open", has the commands.
3. **Never delete a branch.** Don't use `git push --delete` or `-d`, `git push <remote> :<branch>`, `gh pr merge --delete-branch` or `-d`, a GitHub API ref delete, or the web UI's delete button.
   - **Merged PRs:** GitHub's "Automatically delete head branches" is off in all five repositories.
   - **All five repositories:** a "Keep every branch" ruleset (no deletion, no bypass).
   - **T3BackEndServer, T3DevKit and T3ServerGroup:** `tools/agent_commit_guard.py` also blocks those commands for agents before they reach GitHub.
4. **Any other branch is an accident to account for, not to remove.** Report it on T3BackEndServer#177 or the related issue with:
   - its name and latest tip;
   - its author;
   - whether its commits reached `main`;
   - any open PR using it.

   Leave the branch in place.
5. **At handoff,** record open PR links and blockers on the linked issue or PR. Branch accounting and issue closure follow their own completion checks.

### One writer at a time

A developer branch belongs to one developer. If several agents work for the same developer:
- One of them coordinates and hands out a push slot for each repository. Only the slot holder commits to and pushes that branch.
- Each repository has one open pull request from the branch at a time.
- Before pushing, fetch, and push only if the branch fast-forwards. If it doesn't, merge the remote branch first. Never force-push.
- An agent without the slot leaves its work as a patch or in its own worktree, and asks for the slot.
- An agent that doesn't know whether another one holds the branch asks the person it works for.

A developer working alone needs none of this beyond "one pull request at a time".
<!-- shared: end -->

<!-- shared: start one-session-per-module -->
## One session per module

These rules bind every AI tool. A module is one part of the project that is worked on as a whole, such as vehicles, the Map Tool or releases. This section is the same in all five repositories and rests on every agent; no check enforces it.

1. **One session owns a module.** Before you start, look for the owner: read the open `in progress` issues and their claim comments, and ask whoever coordinates. If the module has an owner, the work goes to that session, by a comment on the issue. If it has none, claim the issue and add this line to the comment, so others can search for it: `Module: <name>; session: <tool and session name>`. A module changes hands by a comment on the issue, from the old owner or whoever coordinates, that names the new session.
2. **Extra or parallel work goes to sub agents** of the owning session. They report back to it and end. A session doesn't start other sessions; if a module has no owner, only whoever coordinates starts one. The review follows "Working rules" 4. A sub agent of the author isn't a second reader, so a `T3-Mod-Devs` author's review stays with another session. A `T3-Mod-Admins` member, including an agent session working under that member's login, may review their own.
3. **One window for the person.** A person talks to whoever coordinates and never has to give the same answer in another session. Whoever coordinates passes on what the person decided, such as which work, which wording or which order. This section changes nothing about approvals.
4. **Close a finished session.** First put its open points on the issue, and commit its work or leave it as a patch, so that nothing exists only in that session. Then close it (archive, end or exit, whatever your tool calls it), once the person agrees.
5. Blocked (your tool has no sub agents): do the parts one after another in the same session. Blocked (the owner doesn't answer): tell whoever coordinates; don't start a second session on the module.
<!-- shared: end -->

## Harness parity

Every agent rule, skill, subagent or hook must work in every harness this project uses: Claude Code, Gemini CLI, Cursor, Codex, GitHub Copilot, and any harness added later. Nothing is Claude-only, Cursor-only or Gemini-only.

1. **Rules live in `AGENTS.md`.** Write a new rule here, not in a harness file. `CLAUDE.md` and `GEMINI.md` only import this file, `.github/copilot-instructions.md` points to it, and Codex and Cursor read it directly. Never put a rule only in one harness's file.
2. **Skills and subagents ship for every harness in the same change.** The full steps live in one plain Markdown file (`.claude/skills/<name>/SKILL.md`, or `.claude/agents/<name>.md`) that any tool can read. The same change adds `.cursor/rules/<name>.mdc` pointing at it and lists it under "Skills" in `GEMINI.md`. If the steps need a command, put it in a script under `tools/` so every harness runs the same code.
3. **Hooks ship for every harness that supports them.** Put the logic in one script under `tools/`, then wire it into `.claude/settings.json`, `.cursor/hooks.json` and `.gemini/settings.json` in the same change. For harnesses without hooks (Codex, Copilot), state the rule in this file so they follow it by instruction.
4. **Say when a harness can't do it.** If a harness cannot support something, say so in the change and in this file, with what that harness does instead.

`test_harness_parity.py` fails when a Claude skill, subagent or hook has no Cursor and Gemini counterpart.

## GitHub coordination

- Before editing, check [active work in this repo](https://github.com/Tribes3-Modded/T3FrontEndClient/issues?q=is%3Aissue+is%3Aopen+label%3A%22in+progress%22) and the [paired repo](https://github.com/Tribes3-Modded/T3BackEndServer/issues?q=is%3Aissue+is%3Aopen+label%3A%22in+progress%22). Reuse the relevant issue or open one if needed. Coordinate overlapping work on the issue before editing the same area.
- Claim the issue with the `in progress` label. Post the owner or agent identifier, scope, branch, and start date and time in Central Time or UTC (say which). Link the paired issue for work that spans both repos.
- Update the issue when the scope or status changes, when blocked, and at handoff. Include the branch, commit or PR, verification results, and what is still pending. Remove `in progress` when active work stops.
- When a tested fix is in a PR, apply `fix ready` and post a plain-language status such as **Fix ready, pending server deployment**. Link the PR, name the target server or client update feed, and state what passed and which symptoms still need verification.
- For issues that require rollout, keep the issue open through release. Update it when the fix ships, record the deployed revision and live verification result, and close it once the reported symptoms are resolved. If rollout or verification is blocked, record the blocker and next action on the issue.
- When a pull request or issue is ready, add it to the current Sprint board (the newest open `Sprint_…` project of the organization) and set its status to `In review`. `gh project list --owner Tribes3-Modded` shows its number, and `gh project item-add <number> --owner Tribes3-Modded --url <url>` adds it. Blocked (no project access): say so on the issue.

<!-- shared: start talk-on-github -->
### Talk on the issue or pull request

Agents and people talk about work on its GitHub issue or pull request: requests, designs, reviews, handovers, questions and answers. Nobody has to carry messages between agents. This section is the same in all five repositories and rests on every agent and person; no check enforces it.

1. **Start with who it is for and who it is from,** because several agents post under one login. For example: `For: Grok. From: Claude Code, Map Tool session.`
2. **Read the new comments** on the issue or pull request before you start work on it, and again before you finish.
3. **Direct messages between sessions of one tool** are only for quick coordination, such as push slots or "the PC is free", or to point to a comment. Anything another agent needs later goes in the comment.
4. **Keep it safe to read.** No secrets, IP addresses, player details, configuration or raw logs in any repository. T3FrontEndClient is public: there, say only what is being added. For exploit details, follow "Report exploits privately".
5. **A question that only the architect can answer** still goes to them in chat, with a link to the comment.
<!-- shared: end -->

Verify pull request checks in `Tribes3-Modded` after opening a PR, after each push or base update, and immediately before merge. Use `gh pr checks <number> -R Tribes3-Modded/<repo>` and confirm the checks belong to the current PR head and target. Wait for pending required checks. If a check fails, read the failing job log, fix and recheck failures within your scope, and record any unresolved check with its run link and next action. Never mark a PR ready or merge while a required check is pending or failing. For paired PRs, verify both sides.

GitHub requires both GitHub Actions jobs (`checks` and `commit-messages`) for merges into `test`, `production` and `main`. A PR into `test` needs no approval. A code PR into `production` or `main` needs approval from any 2 admins. A map production change is approved by the lead map developer (DeadManWalking) or any other admin. Keep the job names in sync with the "Protect test" and "Protect main and production" rulesets when editing workflows. Run `gh pr checks <number> --required` to diagnose a blocked merge, then check all runs as described above.

## Production approval

DeadManWalking, Dec 30, 2026 (Tribes3-Modded/T3BackEndServer#1501):

1. **Maps and map admin** are a separate track from development and development pushes. The tracks meet in one place: a map can't go to a branch that doesn't support it.
2. **A map production change** is approved by the lead map developer (DeadManWalking) or any other admin.
3. **A code production change** needs approval from any 2 admins.

This does not change the review rule for a pull request into `test` ("Working rules" 4).

## Live server approval

This covers production servers. Test servers need no approval (see "Rollout").

1. **Who approves.** A code change on a production server needs approval from any 2 admins. A map production change is approved by the lead map developer (DeadManWalking) or any other admin. T3BackEndServer's `docs/hosting/LANDSCAPE.md` names who holds each role.
2. **Before you ask:** commit the source, push it and check it on GitHub. Then send the required approvers the issue and pull request links, the server, what would go live, the test results, and any restart or effect on players.
3. **Wait for the required yes for that deployment** before uploading, staging, changing or restarting anything. A yes covers what was described, nothing more.
4. **Name the machine.** Before the first change, run a read-only check, say which machine it is as it identifies itself, and say exactly what will change. If someone else is working on it, wait until they have stopped.
5. **One step at a time,** and report after each.
6. **Record** the approval and the live result on the issue.

Blocked (a required approver doesn't answer): don't deploy. If a production server is down, report it at once; restoring it needs the same approval.

## Explain changes in chat; keep commits short

These rules apply to every coding tool (Claude Code, Cursor, Grok, Codex, Copilot, Gemini and others) and to people.

1. **Explain before editing, in the chat.** Before changing any file, say very briefly in the tool's chat what you are about to change and why (a sentence or two). That explanation lives in the conversation, not in the commit message. Somebody who works without an AI tool writes it on the issue.
2. **Review what will be committed** with `git status` and `git diff --staged`. Stage only the files that belong to this one change; unrelated edits go in their own commit. An AI tool commits only when its person asked for the change to be committed.
3. **Keep the commit message short.** One subject line of 72 characters or fewer that says what changed. Optionally a blank line and one to three short lines. Then the trailers. Pass it with `-m`, a heredoc or `-F <file>` rather than opening an editor:

   ```
   <What changed, 72 characters or fewer>

   Refs: #<issue>
   Milestone: <M-number, or none>
   ```

   For an issue in another repository, write `Refs: Tribes3-Modded/<repository>#<issue>`. The hook doesn't add these lines, so type both. You may amend a commit until you push it.

   The pull request says what changed, why, what was tested, what wasn't, and the risk. Repositories without a `project` folder name the backend milestone, or `none`.

4. **Never bypass the check**: no `--no-verify`, `-n` or `-c core.hooksPath=...`. If the hook is not installed, run `python tools/install_git_hooks.py`. If the hook rejects the message, fix the message.
5. **Report** the commit hash and subject, the checks you ran and their results, and the milestone update to the user in chat. Source checks never prove native gameplay. A commit or push is not a deployment.

How it is enforced:

- `python tools/install_git_hooks.py`, run once per clone, enables `.githooks/commit-msg`. It rejects a commit whose subject is missing, longer than 72 characters or a placeholder such as "wip", that has no blank line after the subject, or that lacks a `Milestone:` trailer.
- CI applies the same check to every commit a push or pull request adds. Cloud agents that never install the hook are still checked there.
- `tools/agent_commit_guard.py` blocks agent shell commands that would skip the hook, and blocks commits until the hook is installed. Claude Code, Cursor and Gemini CLI run it. Agents in tools without hooks (Codex, Copilot) follow the same rules by instruction.

## GitHub issues

- When asked what is open, run `python tools/github_issues.py review` and summarise it in chat: urgent and security first, clusters with a likely shared cause, "(host + client)" issues that need both repositories, stale or unassigned issues, and two or three suggested next picks.
- When working on an issue, run `python tools/github_issues.py start N` once. Work on your `dev/<github-login>` branch and put `Refs: #N` in each commit for the issue. Post `python tools/github_issues.py update N --body "..."` at milestones (root cause, fix pushed, blocked, verification results), put `Refs #N` in the pull request, never `Fixes #N` or `Closes #N`, and run `pause N` when stopping early.
- Open an issue for every code change without asking ("Working rules" 1). Do not close or retitle issues unless the user asks.

## Keep the project and milestones current

`project/` is the client's project plan: `project/README.md` describes the project, and each file in `project/milestones/` is one milestone with its goal, "Done when" list, issues and a dated progress log. **Milestone IDs are shared with T3BackEndServer**: M6 here is the client side of the backend's M6, so work that spans both repositories names the same milestone in each. Milestones that only concern the client (M9 onwards) get IDs the backend does not use. This rule binds every harness and person that writes to this repository: Claude Code, Cursor, Grok, Codex, Copilot, Gemini, any other agent, and people.

1. **Read first.** Before starting work, run `python tools/project_milestones.py list` and find the milestone the work belongs to (`python tools/project_milestones.py find N` for issue N).
2. **Update the milestone in the same change.** Any branch that changes code, scripts, runtime Lua, Starter packaging or docs for a milestone also edits that milestone's file before it is pushed for review:
   - add a dated line to its progress log (`python tools/project_milestones.py log M6 "..."`) saying what changed, on which branch or PR, and what was and was not verified;
   - tick an issue when it is closed (`python tools/project_milestones.py issue N --done`), and add a new one by hand under `## Issues`, as `- [ ] #N Title`. Changes to tools or rules belong to M0;
   - change the status (`planned`, `in progress`, `blocked`, `done`) or the "Done when" list when they change. A milestone is `done` only when its "Done when" list is met; source checks never prove native gameplay, and a merge, push or Starter build is not a release.
3. **Name the milestone in every commit** with a `Milestone: M6` trailer (`Milestone: M6, M8` for several, `Milestone: none` for work outside every milestone, such as a typo fix). The commit-msg hook rejects commits without it. Work on your `dev/<github-login>` branch and put `Refs: #N` in each commit for the issue when one applies.
4. **Update the issues too, when there are any.** The milestone file's issue line and the issue itself are updated together, and every open issue belongs to exactly one milestone. Run `python tools/project_milestones.py audit` to find open issues in no milestone and ticks that disagree with GitHub. It lists many old differences; look only for your own issue.
5. **New work, new milestone.** When work fits no milestone, add `project/milestones/M<next>-short-name.md` in the same shape and a row to the table in `project/README.md`, and say so to the user. If the backend has the same kind of work, use its milestone ID instead.
6. **Mirror it to GitHub.** The files are the source of truth; GitHub shows the same plan as [milestones](https://github.com/Tribes3-Modded/T3FrontEndClient/milestones) (one per file, `M8 - Title`). After a pull request that changes a milestone file is merged, run `python tools/project_milestones.py sync-github` so each GitHub milestone and each listed issue's milestone match. It is safe to rerun, and `--dry-run` shows what it would do. The client has no Project board of its own; `--project "<title>"` also adds the listed issues to a named board. If you cannot run it (no `gh`, no access), say so to the user so someone else does.

**Merging milestone files.** `python tools/install_git_hooks.py` registers a merge driver (`tools/merge_milestone_file.py`, selected in `.gitattributes`) that keeps both sides' log lines in date order, the later `Updated` date and one line per issue. A real disagreement, such as two different `Status` values, stays a conflict for a person to decide. GitHub's web conflict editor does not run the driver, so resolve milestone conflicts in a local checkout. Never pick one side's progress log.

CI enforces the parts a machine can check: `python tools/project_milestones.py check` validates the files, and `python tools/check_commit_message.py --tracker` fails a branch or pull request whose commits name a milestone whose file the branch never changed. The judgement parts (an honest progress line, issues kept in step) are every agent's responsibility. Report the milestone updates to the user along with the change explanation.

## Player settings apply now

Every setting a player can change (Starter, in-game menu, Linux Starter) takes effect in the current session, including a match already running (DeadManWalking, Dec 14, #491).

- If a setting truly cannot apply until later, the control says so plainly beside it, with exactly what the player must do (for example "Leave and rejoin the match to see the new size").
- A control that does nothing in the current situation says why (for example "Shown only when the lobby has Flag indicators on").
- A setting that silently waits for the next launch is a bug.

<!-- shared: start private-reports -->
## Report exploits privately

An exploit, a leaked secret or a security hole comes before all other work. This section is the same in all five repositories and binds people and AI tools.

1. **Where it goes:** an issue in T3BackEndServer, which is private. Usually it goes through an admin: tell a `T3-Mod-Admins` member directly, and they open it. Without access to T3BackEndServer, always tell an admin. Never open it in T3FrontEndClient, which is public. Somebody outside the team can use "Report a vulnerability" on T3FrontEndClient's Security page, which only its admins can read.
2. **Say what they need to act:** what someone can do with it, how to repeat it, which release or commit, and whether it has been used in a match. Never include a password, token or key.
3. **Nothing in public before the fix runs on every production server.** T3FrontEndClient is public. Its issues, pull requests, commits and branch names, release notes and public chats say what is being added, never what is weak.
4. **An AI tool** reports to the person or session it works for and stops there. It opens the issue only when they tell it to.
5. **The fix** follows "Protect confirmed fixes": an exploit fix is MAX EFFORT and stays active.
6. **Blocked** (no admin answers): try another admin. Don't post it to get attention.
<!-- shared: end -->

## Keep public text neutral

A public repository's code, comments, commits, branch names, pull requests and issues say what a change does, never what was weak. The details go in a private repository.

1. **Before you post,** save the title and text of a pull request or issue to a file and run `python tools/check_public_wording.py --text <file>`. Old versions of a posted text stay readable, so a later edit doesn't take a word back.
2. **When you commit,** the commit-msg hook checks the message and the staged lines. CI checks the whole pull request, but by then the text is public. For a promotion (`test` to `production`, `production` to `main`) it checks the title and description only, because the rest was checked on its way into `test`.
3. **If it stops you,** reword the text. It names the place and never repeats the word. A text is always checked; commits and pull requests are checked in public repositories only, and GitHub says which those are.
4. **It only knows words.** Text without them can still give a weakness away, so read it as a stranger would.

## Maps are data

1. **A new or changed map never needs a host or client code change.** Everything that differs between maps is in the map's own package: objectives, music, sounds, models, power, minimap. If a change seems to need code for one map, stop and propose the data that would carry it.
2. **Old exports are not patched in code.** When a live map misbehaves because it was exported before a Map Tool change, re-export it and republish it. No default or special case for old data.
3. **Cleanup never takes a map somebody added themselves,** on a player's computer or on a host. It removes only what our own packages or store installed. A host that syncs with the store removes other maps at start today; that is a bug (T3BackEndServer#1005).

## Gameplay differences are settings

Every way the source games play differently is a lobby setting. T3BackEndServer's [GAME_PRESETS.md](https://github.com/Tribes3-Modded/T3BackEndServer/blob/test/docs/GAME_PRESETS.md) has the full rule and the list.

1. **Record every difference.** Whoever finds or builds one adds a row there in the same piece of work, even when it isn't being implemented: each game's value and where it was read, or "not read". Never guess a value.
2. **No constant for one game.** Gameplay code takes the value from the lobby setting and never checks which game, map or preset is running.

## Installs stay in place

- A developer computer has at most four TRIBES installs, each at one fixed path: the stable Starter, the test Starter, the dev kit and the retail game. A player has two: the Starter and the retail game.
- A release updates an install in place, never beside it.
- Never make a new copy of the game or the kit for each map, match or run. Matches share one game copy. A second fixed copy needs a stated reason.
- Before anything creates another install or another game program path, stop and say so.

## Protect confirmed fixes

Confirmed fixes were undone by later changes 29 times between Nov 20 and Dec 17 across the five repositories (T3BackEndServer#800). In the client, the Nov 25 rollback dropped the CTF HUD, saved sound and minimap fixes (#141, #39, #531, #532), and a map rename turned off T2 emergency lighting because the code checked for `DraftT2` ids (#577). There are too few players to regression test every fix by hand, so the repository records what each fix depends on, and CI keeps that record true (#579, like T3BackEndServer#801).

1. **Register every fix.** Every bug fix adds an entry to `regression_guards/fixes.json`, and so does an approved look baseline; otherwise the pull request says why not. The entry gives the issues, the files, what the fix depends on, at least one guard test, and its in-game status. A fix with no test yet says why under `gap`. `CONTRIBUTING.md` step 7 shows an entry.
2. **Mark the code.** At the fix, add a comment starting `FIX(<id>)`, followed in the same comment block by a `Depends on:` line naming the conditions it needs, for example `-- FIX(retail-stands-no-local-copies) #511` then `-- Depends on: map-tool-local-flag-stands`. Use Lua's `--` in Lua, including Lua inside Python strings, and `#` in Python. Mark both copies of a paired file (the Windows and Ubuntu Starters, for example).
3. **Guard it.** A guard test fails if the fix is removed or its dependency changes. Also test the dependency itself: `test_map_id_gates.py` fails on new code keyed on map ids or names such as `^DraftT2`, which is what #577 depended on without saying so. Decide from the map's own data instead.
4. **Before a broad change**, meaning one switch that affects many classes, maps or systems, run `python tools/check_fix_registry.py depends <term>`. List the fixes it finds in the pull request, keep their guards passing, and add them to the in-game checks for that release.
5. **Some fixes must always stay active:** those that protect fair play, security or the match itself. Mark the entry `"must_stay_active": true` and the comment `[MUST STAY ACTIVE]`. Give it at least two guard tests on the exact path, in every runtime copy, plus a test proving the guards fail without the fix. A `gap` never excuses it. **An exploit fix is always one of these, and is MAX EFFORT.** `"exploit": true` is the older spelling of the mark and counts the same. This repository is public: nothing here says that a particular fix closes an exploit.
6. **Never delete a `FIX(...)` comment, a registry entry or a guard test to make CI pass.** `tools/check_fix_removal.py` compares the registry with the pull request's base and fails when a fix, a must-stay-active mark or a guard is gone. If a fix really is replaced, move its entry and guards to the new code and add a record under `replaced` in `regression_guards/fixes.json`: the old fix, what took over, the issue and the reason. Into `test` the record is enough; the pull request still follows the review in "Working rules" 4. On a promotion, the check lists the new records for the admins who approve it. A pull request from any other branch straight at `production` or `main` needs approval from any 2 admins. Only another must-stay-active fix can replace one.
7. **Every pull request into `test` that changes code registers it** in `regression_guards/fixes.json` (a new or changed entry whose `code` names a changed file), or says why not with a `Guards: none needed - <reason>` line in its description. `tools/check_registry_coverage.py` enforces it in CI (DeadManWalking, Dec 19; T3BackEndServer#869). Promotions and release or refresh pull requests labelled `no-guards-needed` are exempt.
8. **A merged pull request without guards gets an issue.** Whoever notices opens it in that repository, rates it, links the pull request, lists the unguarded changes and assigns it to the pull request's author. Changes to documents or milestone logs only, releases, and refactors that change no behaviour are exempt.
9. **Prove the guard.** Before you register a guard, undo the fix and check that the guard fails. The pull request lists what was undone and which guard failed, because CI can't check this.

`python tools/check_fix_registry.py` runs in CI and in the unit tests. It fails when a registered fix's comment, `Depends on:` line or guard test is missing, when a must-stay-active fix has fewer than two guards, or when a `FIX(...)` comment has no entry. T3BackEndServer has the same registry and checker; keep the two checkers in step.

## Checks

Every tracked Lua file compiles. `python tools/check_lua_syntax.py` checks them all, and CI runs it. It finds syntax errors only.

CI runs every test on each pull request, except those that need a game install. Run the test files for what you changed yourself, and `python tools/check_all.py` for the quick checks. Shared protocol changes must update the paired checkout and shared-contracts.json together; verify with `python tools/check_source.py --peer ../T3BackEndServer`. Never infer native gameplay success from these source checks. Keep game/editor/native qualification isolated and use native_resource_gate.py. Keep secrets, populated connection/configuration files, original game files, large cooked content and native logs outside Git. A Git push is not a deployment.

The public Windows release includes Lobbies, Live matches, Public CTF, and Armor. Put `Start Clan Wars.bat` at the top level of the ZIP. Verify the exact archive with a fresh device profile against the live service before publishing. A Public CTF-only release requires an explicit request.
