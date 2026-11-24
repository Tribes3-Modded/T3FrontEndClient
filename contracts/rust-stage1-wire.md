# Clan Wars Rust UDP protocol

The standalone Rust host and Unreal test client use version 8 of the Clan Wars UDP protocol. The Rust crate owns the codec. Unreal stages the matching `tribes_rust` library and its C ABI version 2 header from the backend checkout. The library, host and adapter are built together for this prototype.

## Input acknowledgements

The five-byte header is ASCII `T3RS` followed by `0x08`. Each packet has a one-byte kind after the header. Multibyte values are little-endian. Packets fit within 1,200 bytes.

The host sends kind 5 at 20 Hz after stepping its 60 Hz simulation. Each recipient gets the same authoritative snapshot data followed by its own acknowledgement. A byte of `0` means no input has been applied. A byte of `1` is followed by the last applied input sequence as a `u32`. Zero is a valid sequence after wrap. Other tags are invalid. The match-event acknowledgement remains part of the client input packet and tracks a separate reliable event stream.

The client predicts its own motion with the shared Rust movement function after validating the map fingerprint. On each newer snapshot it uses the authoritative pilot state and replays commands newer than the applied sequence. The server uses the most recent input available each tick and can supersede older commands received in the same tick. After losing more than 30 commands of history the client shows authoritative motion until it receives an acknowledgement that covers the missing history. Damage, possession, projectiles and scores come from the host.

## Round state

The host appends a 32-bit round number and a one-byte active flag after the snapshot acknowledgement. A 64-bit event sequence and the recipient session nonce follow. It is the event cursor at the beginning of the round. Round numbers start at 1. The owning lobby controller uses a local process interface.

A successful full or keep-score restart keeps the UDP endpoint and each connected player's ID and team. It increments the round number, reseats players at their starts, and resets the per-player input sequence. The input packet (kind 2) carries the round number followed by the session nonce. The join response (kind 4) ends with its round number. Kind 6 carries the round number and session nonce immediately after its packet kind. The host rejects inputs from other rounds. The client discards queued events and predicted commands when accepting a newer round, ignores prior-round packets, and resumes reliable events from the new round's event cursor. The host's packet tick continues increasing across rounds.

While a match is prepared, counting down or finished, the active flag is `0` and the server still exchanges snapshots and heartbeats. The client shows authoritative movement until the flag becomes `1`. The server only acknowledges input as applied when the simulation advances. Hosts and clients require matching wire versions.

## Private lobby admission

The local Rust lobby allocates one ticket per device on the selected team. It returns the ticket only through the member's TLS-authenticated lobby session. Clients pass the 64-character hexadecimal value to the Rust adapter before joining. They send the decoded 32 bytes at the end of kind 1. An open standalone host accepts a join without a ticket. A rostered host requires a matching ticket and team. Each ticket permits one live seat and retains the pilot ID and team after disconnect.

The session nonce binds inputs, leaves, snapshots and events to the connected client instance. A replacement connection gets fresh input and event cursors. Bit 3 in the input flags reports that the client has constructed its scene. The Rust match service keeps the initial countdown on hold until every rostered seat has reported loaded. A disconnect during the countdown returns the match to preparation. Ticket-bearing UDP is available on loopback and on the configured private Tailscale address. Tailscale seats also bind a ticket to the device's address.

## Disc aim and impact events

After the kind 2 player ID and sequence, the input fields are `move_x`, `move_y`, `aim_x`, `aim_y`, `aim_z`, then the input flags. Movement axes use −1, 0, or 1. Each aim component is a signed byte in −127 to 127 and points along the shot direction in map space. The simulation normalizes the direction and refuses to fire a zero aim vector. Aim is independent of movement. The ABI control structure remains eight bytes and places `aim_z` in the byte after `buttons`.

Match event tag 6 is a disc impact. Its common fields are the host tick, event tag, shooter's team and shooter's pilot ID. Its payload is a `u32` disc ID followed by three `i32` coordinates in centimetres. An impact is followed by any resulting disc-hit records (tag 5), one per damaged pilot. Damage records carry the target's remaining health and the impact position. The C event kind for impact is `T3RUST_DISC_IMPACT` (7). Every observer gets the same ordered impact and hit events through the existing acknowledgement stream, and the snapshot carries the resulting health and knockback velocity.
