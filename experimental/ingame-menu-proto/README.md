**Before any client PR from dev/aoakeley into test: add a revert commit of a6eea5e (this TEST-ONLY prototype) on dev/aoakeley. No reset; the commit stays in history as the backup.**

# TEST-ONLY: in-game menu prototype

Local prototype for running the Phoenix Rising menu inside retail `TribesRivals.exe`
(no separate `TribesRecovered.exe`). Nothing here ships, and it stays out of pull
requests until DMW decides.

- `stage_and_run.py` stages a private, hardlinked/junctioned copy of an existing
  Starter game install outside the repository, writes `menu.lua` as the UE4SS
  launcher script, and runs the game under the native resource gate and an owned Job.
- `menu.lua` boots the offline standalone menu map, draws a UMG lobby list from
  `menu-state.txt`, writes `join-request.txt`, and travels the same process to the
  endpoint in `join-ready.txt`.
- `helper.py` is the windowless Starter-side helper loop (file exchange only).

## After the prototype: leaving a match (DMW design note, 2026-12-10)
- F8 (and exchange/leave.txt) is prototype-only.
- The real build hooks the retail ESC menu's "Leave Match". It leaves the seat through the Starter (the helper's LEAVE: public_leave or the match leave action), then returns the same process to the offline menu map.
- Merge it with the ESC handling already in lua/client.lua (RegisterKeyBind ESCAPE and the post-match escape work); don't add a second ESC hook.
- Not built yet.
