# Your first change

For people and AI tools. The rules are in `AGENTS.md`; this page is the path through them. It is the same in all five Tribes3-Modded repositories. Replace `<repository>` with the name of this one, `<your-login>` with your GitHub login in lowercase, and `<N>` with a number.

**1. Install Python 3 first**, then Git and the [GitHub CLI](https://cli.github.com) (`gh`). Use Python 3.13. `python --version` or `python3 --version` must print a 3 before you do anything else. The commit hook, the checks and the agent guard all run on Python. Without it, the guard refuses every shell command an AI tool tries here, so do this step yourself before you open the repository in one.

**2. Check your access.** Run `gh repo view Tribes3-Modded/<repository> --json viewerPermission`. `WRITE`, `MAINTAIN` or `ADMIN` means Write below; `READ` means Read. Without `gh`, ask an admin. Access comes from the organization's GitHub teams: an admin (`T3-Mod-Admins`) puts you in the right one.

With Read, ask an admin before you start in any repository except T3FrontEndClient. The other four are private, and GitHub is set to run no checks there on a pull request from a fork. The required checks would then never pass, so we expect it can't be merged. Nobody has tried the Read route yet (Dec 23), in any repository. If a step fails, tell an admin.

**3. Get the code.** An AI tool first asks its person whether another agent is using the branch. If one is, follow "One writer at a time" in `AGENTS.md`.

| With Write | With Read |
|---|---|
| Clone the repository. | Fork it, clone your fork, and add the original as `upstream`. |
| `git switch --no-track --create dev/<your-login> origin/test` | `git fetch upstream`, then `git switch --no-track --create dev/<your-login> upstream/test` |

This is your one branch, and you keep it. If it is already on GitHub, run `git switch dev/<your-login>` and then `git merge origin/test` (with Read, `git fetch upstream` and `git merge upstream/test`). One pull request at a time: `gh pr list -R Tribes3-Modded/<repository> --head dev/<your-login>` shows whether the branch has an open one. If it has, don't commit to the branch for anything else. Follow "A second change while your pull request is open" at the end of this page.

**4. Set up the checkout.** If there is a `requirements-dev.txt`, make a virtual environment and install it there:

| | Windows (PowerShell) | Linux |
|---|---|---|
| Create it | `python -m venv .venv` | `python3 -m venv .venv` |
| Turn it on, in every new terminal | `.venv\Scripts\Activate.ps1` | `. .venv/bin/activate` |
| Install | `python -m pip install -r requirements-dev.txt` | the same |

Then run `python tools/install_git_hooks.py`, once per clone. Run it again if you move or delete the virtual environment. Use the virtual environment for every `python` command on this page.

**Start your AI tool in the clone's own folder.** The agent guard loads only from there; started anywhere else, the tool runs without it. Claude Code must be version 2.1.295 or later, because the guard uses a hook setting from [that version](https://code.claude.com/docs/en/hooks). If you use Claude Code in a terminal, `claude --version` shows it. If you use the desktop app, install the app's updates.

**5. Read all of `AGENTS.md`.** Claude Code, Gemini CLI, Cursor, Codex and Copilot find it by themselves. With any other tool, tell it to read the file first. If your tool has no hooks (Codex, Copilot and most others), nothing stops a mistake on your computer, so follow the rules yourself. If you can't open a page it links to, ask an admin.

**6. Pick an issue and claim it.** **An exploit or a leaked secret never goes in a public repository**; see "Working rules" 11.

- **Look first:** `gh issue list -R Tribes3-Modded/<repository> --search "<words>"`. Skip an issue marked `in progress`: somebody has it. Skip one marked `fix ready`: its fix is in a pull request or already merged.
- **Or open one,** in the repository whose files change: `gh issue create -R Tribes3-Modded/<repository> --title "<what>" --body-file <file> --label "impact: low"`. `impact: high` breaks matches, crashes, blocks play or is a security problem. `impact: medium` affects some players, maps or features. `impact: low` is cosmetic, minor or nice to have. Say what happens, what should happen instead, and which file or message it is about. A broad umbrella issue doesn't count: open a small one and link it. If an issue mixes work for now with work for later, do the part for now, and open an issue for the rest.
- **Claim it:** `gh issue edit <N> -R Tribes3-Modded/<repository> --add-assignee @me --add-label "in progress"`. Then comment with your name or tool, what you will change, your branch and the start time, in Central Time or UTC (say which).
- **With Read** you can't set labels or assign yourself, so leave out `--label` and skip `gh issue edit`. Write the impact and your claim in the text, and an admin sets the rest.

**7. Make one change.** Say what you will change and why before you edit: an AI tool in its chat, a person on the issue. Add a test that fails without your fix, and prove it by undoing the fix once. Tests and documents don't count as code.

- **Every bug fix gets an entry** in `regression_guards/fixes.json`. For a new feature in a file that has an entry, add its test to that entry. If neither fits, the pull request says `Guards: none needed - <reason>`.
- **Milestone file:** if the repository has a `project` folder, add your issue under `## Issues` in the milestone file by hand (`- [ ] #<N> <title>`) and add a log line. Without that folder, there is no milestone file to update.

An entry looks like this. The `id` is a short name you choose:

```json
{
  "id": "idle-energy-refill",
  "issues": [123],
  "summary": "Energy refills while a player stands still.",
  "code": ["lua/energy.lua"],
  "depends_on": ["The host sending energy updates to idle players."],
  "guards": ["test_energy.EnergyTests.test_an_idle_player_refills"],
  "in_game": "Pending: check on a test server."
}
```

Every file under `code` also gets a comment at the fix. Lua uses `--`, Python uses `#`:

```lua
-- FIX(idle-energy-refill) #123: energy refills while a player stands still.
-- Depends on: the host sending energy updates to idle players.
```

If nothing can be seen in the game, write "Not gameplay" and the reason under `in_game`. `python tools/check_fix_registry.py` checks the entry and the comment.

**8. Test it.** First simulate your fix as "Working rules" 3 in `AGENTS.md` says: each step failing, every way in and out, and the real log. Then run the test files for what you changed, not the full suite. Find them with `git grep -l "<function or file you changed>" -- "test_*.py"`, and run each with `python -m unittest <name without .py>`. "Checks" in `AGENTS.md` says which tests CI runs here.

**9. Commit.** An AI tool commits only when its person asked for it. Type both last lines yourself:

```
<What changed, 72 characters or fewer>

Refs: #<N>
Milestone: <M-number, or none>
```

- **Milestone:** use the one named on the issue. If there is none, choose the one whose "Done when" list your change helps, from `project/milestones`. A repository without that folder uses [the backend's list](https://github.com/Tribes3-Modded/T3BackEndServer/tree/test/project/milestones). Changes to tools, rules or documents are M0 where there is a `project` folder, and `none` where there isn't.
- **An issue in another repository:** write `Refs: Tribes3-Modded/<repository>#<N>`.
- **A `Co-Authored-By:` line** after these two is allowed, not required.
- You may amend a commit until you push it.

**10. Check it and push.** Run `git fetch --all`, then `python tools/check_all.py`. Then run `git push -u origin dev/<your-login>`. Never push to `test`, `production` or `main`.

**11. Open a pull request into `test`.** Write its text to a file outside the repository, for example in your temp folder, and run `python tools/check_all.py --pr-text <file>`. Say what changed and why, what you tested, what you didn't, what still needs a check in the game ("not gameplay" is an answer), and the risk. Add `Refs #<N>` and, if you need it, the `Guards:` line. Then run `gh pr create -R Tribes3-Modded/<repository> --base test --head dev/<your-login> --title "<title>" --body-file <file>`. With Read, the head is `<your-login>:dev/<your-login>`.

Then show that it is ready:
- **Labels,** once your tests pass: `gh issue edit <N> -R Tribes3-Modded/<repository> --add-label "fix ready" --remove-label "in progress"`.
- **Sprint board:** `gh project list --owner Tribes3-Modded` shows the boards. Add the pull request to the newest open `Sprint_…` with `gh project item-add <number> --owner Tribes3-Modded --url <url>`, and set its status to `In review` on the board's page. If GitHub refuses, say so on the issue.

**12. Wait for the checks:** `gh pr checks <N> -R Tribes3-Modded/<repository>`. If one fails, read its message and push a fix. If none start, ask an admin. With Read, an admin may have to start them the first time.

**13. Merge.** With Write, once every check has passed and the review in "Working rules" 4 of `AGENTS.md` is in: a `T3-Mod-Admins` member may review and merge their own pull request into `test`; a `T3-Mod-Devs` member still needs a review from somebody other than them. Then run `gh pr merge <N> -R Tribes3-Modded/<repository> --merge`. With Read, ask an admin. If you changed a milestone file, run `python tools/project_milestones.py sync-github` after the merge.

**14. After the merge.** Keep your branch, and leave the issue open until its result is confirmed. A tool or a document is confirmed once it is in `test` and somebody has used it there. Anything that runs on a server or in the game is confirmed after it is deployed and checked live.

## A second change while your pull request is open

Make it in a second folder that starts from `test`, so your open pull request doesn't change and the checks judge only the new work. This makes no new branch. With Read, write `upstream` instead of `origin`.

**Start,** in your clone:

```
git fetch origin
git worktree add --detach ../<repository>-next origin/test
cd ../<repository>-next
```

Follow steps 6 to 9 there, with the same virtual environment turned on. Run the tests and `python tools/check_all.py` there too. Don't push yet.

**After the open pull request is merged,** in the second folder:

```
git fetch origin
git rebase origin/test
python tools/check_all.py
git rev-parse HEAD
```

Run your tests again. The rebase is safe because nobody has these commits yet; never rebase one that you have pushed. The last command prints your newest commit.

**Then in your clone,** bring it onto your branch:

```
git switch dev/<your-login>
git merge --ff-only <that commit>
```

If the merge is refused, your branch holds something that `test` doesn't have. Stop and ask an admin. Otherwise go on with step 10. After the push, `git worktree remove ../<repository>-next` removes the second folder.

## Stuck?

Write what blocked you on the issue and stop. Never go around a check.
