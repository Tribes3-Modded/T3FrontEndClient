# Local Play

Local Play runs a private match with bots on your own PC. The Starter runs a private host on this PC, opens its
lobby in the Local Play window, and joins you to the match. Local Play runs through the Windows Starter.

## From the Starter

Select **Local Play** in the left menu. The page opens with your last choices: mode, map, bots and score limit.
Select **Start**: the Starter starts the private host on this PC if it isn't running, creates the lobby with those
choices, and puts you in the match.

- The maps listed and the bots limit come from the Local Play host installed with this Starter, before it runs,
  so they are there on the first visit too. The limit is this PC's team size by the host's own rule (half its match
  slots: 24 slots give 12 per team).
- The bots start at that team size until you choose and Start once; after that the page keeps your choice,
  0 included.
- Leaving Local Play stops the host it started. The **Start local host** button on the Play page still works as
  before.

If this install has no Local Play host, the entry stays visible but disabled, with the reason shown under it.

## Start options

The measuring and test kits start a Local Play match with start options:

```
"Start Phoenix Rising.bat" --local-play --map <map id or name> --mode ctf|tdm|arena --bots <0-12> --score <0-50> --start
```

| Option | What it does |
|---|---|
| `--local-play` | Opens the classic Starter straight into Local Play, with no server sign-in. |
| `--map` | A map installed for Local Play, by its id or its name. Without it the host's default map is used. |
| `--mode` | `ctf` (default), `tdm` or `arena`. The full names ("Team Deathmatch") work too. |
| `--bots` | The lobby's bot number, the same as its bots box. With bot fill (the box says **Fill to (per team)**) each team is filled to that many players. More than the host's team size (half its match slots: 7 with 14 slots) plays at that team size, and the status line and `LOCAL_PLAY|bots lowered|asked=…|host=…` say so. A host that refuses it stops Local Play with its reason, and the lobby stays open. Without it the lobby keeps its setting. |
| `--score` | The score limit, 1 to 50, or 0 for none; the time limit stays as it is. Not for Arena, which is won by rounds. Without it the lobby keeps its setting. |
| `--start` | Starts the match once the lobby is ready, and the Starter joins you. Without it the lobby waits for you. With no `--bots` and no bots kept by the lobby, the Local Play window says the match has no bots. |

Options also take the `--map=Katabatic` form. They apply to that one launch and are never saved.

**Wrong values.** A wrong option or value (an unknown mode, bots out of range, `--map` without `--local-play`)
stops the launch with a message saying what is wrong. The map and mode are then checked against the maps installed
for Local Play and the modes allowed for that map. A map or mode that isn't there stops before any lobby is made,
and the Local Play window lists what is allowed.

**Launcher log.** Every Local Play start writes one line to `launcher.log`: `LOCAL_PLAY|ready|map=…|bots=…|score=…|start=…`, or `LOCAL_PLAY|failed|step=…|reason` naming the step the host refused. When a changed setting makes the host close its prepared match first, `LOCAL_PLAY|waiting|previous preparation closing` comes before the start. Start options run once the Starter is free, whether its first step worked or not (`LOCAL_PLAY|start options|running after the first job|caps=ok` or `caps=failed`; a Local Play start has no server, so it is usually `caps=failed`); a start that doesn't go ahead writes `LOCAL_PLAY|not started|<reason>`. A lost connection or an ended session is handled as anywhere else in the Starter.

**One path.** The Local Play entry, the start options and (later) the Local Play page's Start button all run the
same steps: start the host, create the lobby with the map and mode, set the bots, take a team, start the match, and
join. Once the host places players on a team when they join (T3BackEndServer#1592), the team step finds one set
and does nothing.
