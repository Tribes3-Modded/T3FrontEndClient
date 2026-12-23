# Your first change

For people and AI tools. The rules are in `AGENTS.md`; this page is the path through them. It is the same in all five Tribes3-Modded repositories.

**1. Install Python 3 first**, then Git. Use Python 3.13. `python --version` or `python3 --version` must print a 3 before you do anything else. The commit hook, the checks and the agent guard all run on Python. Without it, the guard refuses every shell command an AI tool tries here, so do this step yourself before you open the repository in one.

**2. Check your access.** Run `gh repo view Tribes3-Modded/<repository> --json viewerPermission`. `WRITE`, `MAINTAIN` or `ADMIN` means Write below; `READ` means Read. Without `gh`, ask an admin. Access comes from the organization's GitHub teams: an admin (`T3-Mod-Admins`) puts you in the right one.

**3. Get the code.**

| With Write | With Read |
|---|---|
| Clone the repository. | Fork it, clone your fork, and add the original as `upstream`. |
| `git switch --create dev/<your-login> origin/test` | `git fetch upstream`, then `git switch --create dev/<your-login> upstream/test` |

Use your GitHub login in lowercase. This is your one branch, and you keep it.

**4. Set up the checkout.** If there is a `requirements-dev.txt`, run `python -m pip install -r requirements-dev.txt`. Then run `python tools/install_git_hooks.py`, once per clone. If you use Claude Code, it must be version 2.1.295 or later (`claude --version`), because the guard uses a hook setting from [that version](https://code.claude.com/docs/en/hooks).

**5. Read all of `AGENTS.md`.** Claude Code, Gemini CLI, Cursor, Codex and Copilot find it by themselves. With any other tool, tell it to read the file first. If your tool has no hooks (Codex, Copilot and most others), nothing stops a mistake on your computer, so follow the rules yourself.

**6. Pick an issue.** Find an open one or open a new one. Check that nobody has it `in progress`, then claim it. **An exploit or a leaked secret never goes in a public repository**; see "Working rules" 11.

**7. Make one change.** Say what you will change and why before you edit. Add a test that fails without your fix. Register the fix in `regression_guards/fixes.json`, or write in the pull request why it needs no guard. Update the milestone file if the repository has a `project` folder.

**8. Check it.** Run the tests for what you changed and `python tools/check_fix_registry.py`.

**9. Commit and push** to `dev/<your-login>`, with a short subject and a `Milestone:` line. Never push to `test`, `production` or `main`.

**10. Open a pull request into `test`** with `Refs #N`, what you tested and what still needs a check in the game.

**11. Wait for the checks.** If one fails, read its message and push a fix. If none start, ask an admin.

**12. Merge.** With Write, merge it yourself with a merge commit once every check has passed. With Read, ask an admin.

**13. After the merge.** Leave the issue open and keep your branch. A merge isn't a deployment. The issue closes when the result is confirmed.

**Stuck?** Write what blocked you on the issue and stop. Never go around a check.
