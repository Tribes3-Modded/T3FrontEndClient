# M7: Stats, demos and achievements (client side)

- Status: in progress
- Updated: 2026-12-22
- Target: not set
- Repos: client, backend

## Goal

Players see match results, career and ranked stats in the Starter, earn achievements, and can replay matches. This is the client side of T3BackEndServer's M7.

## Done when

- [ ] The Starter Stats page shows Ranked and Pubs boards from the shared stats store, sortable by each stat, with players and bots kept apart.
- [ ] Each issue below is verified against real results from a test server, and closed.

## Issues

- [ ] #443 Stats page: Ranked and Pubs tabs, sortable boards, mid-airs by weapon, Top 5 bots (host + client)

## Progress log

- 2026-12-13: Milestone created to match backend M7. Added #443, the client half of backend #668: a Stats page with Ranked and Pubs tabs, sortable boards, seasons and metal badges. Planning only; no code yet. Earlier Stats work (#382 and Career) stays logged in M6.
- 2026-12-13: Refs #443. Add all-time Ranked and Pubs boards on supported hosts with server-side sorting and metal symbols. Season, personal and per-weapon coverage and player checks remain.
- 2026-12-13: Refs #443. Mark the local keyed player in both all-time pools without matching display names or generating an identity.
- 2026-12-13: Refs #443. Show My stats with single-match records and recent game history per pool on supporting hosts. Reject mismatched identities and pools.
- 2026-12-13: Refs #443. Show sampled peak km/h on supporting Ranked and Pubs boards, records and recent games. Preserve missing data and measured zero as different states.
- 2026-12-13: Refs #443. Display observed average and longest life on supported career boards, records and game history.
- 2026-12-13: Refs #443. Show longest observed kill in metres on supported boards, personal records and recent games.
- 2026-12-13: Refs #443. Add an optional Top 5 bots view to each supported player board with independent results and navigation.
- 2026-12-13: Refs #443. Select seasons independently for Ranked and Pubs with consistent personal and bot results.
- 2026-12-13: Refs #443. Show sortable mid-air kills and personal records when advertised. Missing observations stay blank. Per-weapon stats and live checks remain.
- 2026-12-13: Refs #443. Add sortable aggregate retail base repair and destruction columns and personal records on supporting servers. Individual asset attribution remains separate.
- 2026-12-22: T3BackEndServer#780 (dev/t24085) Pubs mode and map selectors with scoped bests and bot results. Requires backend #976. Dev playtest pending.
