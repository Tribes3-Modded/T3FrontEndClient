# Your first change

For people and AI tools. The rules are in `AGENTS.md`; this page is the path through them. It is the same in all five Tribes3-Modded repositories. Replace `<repository>` with the name of this one, `<your-login>` with your GitHub login in lowercase, and `<N>` with a number.

**1. Install Python 3 first**, then Git and the [GitHub CLI](https://cli.github.com) (`gh`). Use Python 3.13. `python --version` or `python3 --version` must print a 3 before you do anything else. The commit hook, the checks and the agent guard all run on Python. Without it, the guard refuses every shell command an AI tool tries here, so do this step yourself before you open the repository in one.

**2. Check your access.** Run `gh repo view Tribes3-Modded/<repository> --json viewerPermission`. `WRITE`, `MAINTAIN` or `ADMIN` means Write below; `READ` means Read. Without `gh`, ask an admin. Access comes from the organization's GitHub teams: an admin (`T3-Mod-Admins`) puts you in the right one.

With Read, ask an admin before you start in any repository except T3FrontEndClient. The other four are private, and GitHub runs no checks there on a pull request from a fork, so it can't be merged. Nobody has tried the Read route from start to end yet (Dec 22). If a step fails, tell an admin.

**3. Get the code.**

| With Write | With Read |
|---|---|
| Clone the repository. | Fork it, clone your fork, and add the original as `upstream`. |
| `git switch --no-track --create dev/<your-login> origin/test` | `git fetch upstream`, then `git switch --no-track --create dev/<your-login> upstream/test` |

This is your one branch, and you keep it. If it is already on GitHub, run `git switch dev/<your-login>` and then `git merge origin/test` (with Read, `git fetch upstream` and `git merge upstream/test`). One pull request at a time: if the branch has an open one, finish that first. Until it is merged, keep other work in your own clone and don't push it.

**4. Set up the checkout.** If there is a `requirements-dev.txt`, make a virtual environment and install it there:

| | Windows (PowerShell) | Linux |
|---|---|---|
| Create it | `python -m venv .venv` | `python3 -m venv .venv` |
| Turn it on, in every new terminal | `.venv\Scripts\Activate.ps1` | `. .venv/bin/activate` |
| Install | `python -m pip install -r requirements-dev.txt` | the same |

Then run `python tools/install_git_hooks.py`, once per clone. Run it again if you move or delete the virtual environment. Claude Code must be version 2.1.295 or later, because the guard uses a hook setting from [that version](https://code.claude.com/docs/en/hooks). `claude --version` shows it; in the desktop app, install the app's updates instead.

**5. Read all of `AGENTS.md`.** Claude Code, Gemini CLI, Cursor, Codex and Copilot find it by themselves. With any other tool, tell it to read the file first. If your tool has no hooks (Codex, Copilot and most others), nothing stops a mistake on your computer, so follow the rules yourself. If you can't open a page it links to, ask an admin.

**6. Pick an issue and claim it.** **An exploit or a leaked secret never goes in a public repository**; see "Working rules" 11.

- **Look first:** `gh issue list -R Tribes3-Modded/<repository> --search "<words>"`. Skip an issue marked `in progress`: somebody has it. Skip one marked `fix ready`: its fix is in a pull request or already merged.
- **Or open one,** in the repository whose files change: `gh issue create -R Tribes3-Modded/<repository> --title "<what>" --body-file <file> --label "impact: low"`. `impact: high` breaks matches, crashes, blocks play or is a security problem. `impact: medium` affects some players, maps or features. `impact: low` is cosmetic, minor or nice to have. A broad umbrella issue doesn't count: open a small one and link it.
- **Claim it:** `gh issue edit <N> -R Tribes3-Modded/<repository> --add-assignee @me --add-label "in progress"`. Then comment with your name or tool, what you will change, your branch and the start time in Central Time.
- **With Read** you can't set labels or assign yourself, so leave out `--label` and skip `gh issue edit`. Write the impact and your claim in the text, and an admin sets the rest.

**7. Make one change.** Say what you will change and why before you edit: an AI tool in its chat, a person on the issue. Add a test that fails without your fix, and prove it by undoing the fix once. Register a fix in `regression_guards/fixes.json`. For a new feature in a file that has an entry, add its test to that entry. If neither fits, the pull request says `Guards: none needed - <reason>`. Tests and documents don't count as code. If the repository has a `project` folder, add your issue under `## Issues` in the milestone file by hand (`- [ ] #<N> <title>`) and add a log line. Changes to tools or rules belong to M0.

**8. Test it.** Run the test files for what you changed, not the full suite. "Checks" in `AGENTS.md` says which tests CI runs here.

**9. Commit.** Type both last lines yourself:

```
<What changed, 72 characters or fewer>

Refs: #<N>
Milestone: <M-number, or none>
```

For an issue in another repository, write `Refs: Tribes3-Modded/<repository>#<N>`. You may amend a commit until you push it.

**10. Check it and push.** Run `git fetch --all`, then `python tools/check_all.py`. Then run `git push -u origin dev/<your-login>`. Never push to `test`, `production` or `main`.

**11. Open a pull request into `test`.** Write its text to a file outside the repository and run `python tools/check_all.py --pr-text <file>`. Say what changed and why, what you tested, what you didn't, what still needs a check in the game ("not gameplay" is an answer), and the risk. Add `Refs #<N>` and, if you need it, the `Guards:` line. Then run `gh pr create -R Tribes3-Modded/<repository> --base test --head dev/<your-login> --title "<title>" --body-file <file>`. With Read, the head is `<your-login>:dev/<your-login>`.

**12. Wait for the checks:** `gh pr checks <N> -R Tribes3-Modded/<repository>`. If one fails, read its message and push a fix. If none start, ask an admin. With Read, an admin may have to start them the first time.

**13. Merge.** With Write, once every check has passed: `gh pr merge <N> -R Tribes3-Modded/<repository> --merge`. With Read, ask an admin. If you changed a milestone file, run `python tools/project_milestones.py sync-github` after the merge.

**14. After the merge.** Keep your branch, and leave the issue open until its result is confirmed. A tool or a document is confirmed once it is in `test` and somebody has used it there. Anything that runs on a server or in the game is confirmed after it is deployed and checked live.

**Stuck?** Write what blocked you on the issue and stop. Never go around a check.
