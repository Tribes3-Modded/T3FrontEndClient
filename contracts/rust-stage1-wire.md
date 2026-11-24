# Clan Wars Rust UDP protocol

The standalone Rust host and Unreal test client use version 6 of the Clan Wars UDP protocol. The Rust crate owns the codec. Unreal stages the matching `tribes_rust` library and its C header from the backend checkout. The library, host and adapter are built together for this prototype.

## Input acknowledgements

The five-byte header is ASCII `T3RS` followed by `0x06`. Each packet has a one-byte kind after the header. Multibyte values are little-endian. Packets fit within 1,200 bytes.

The host sends kind 5 at 20 Hz after stepping its 60 Hz simulation. Each recipient gets the same authoritative snapshot data followed by its own acknowledgement. A byte of `0` means no input has been applied. A byte of `1` is followed by the last applied input sequence as a `u32`. Zero is a valid sequence after wrap. Other tags are invalid. The match-event acknowledgement remains part of the client input packet and tracks a separate reliable event stream.

The client predicts its own motion with the shared Rust movement function after validating the map fingerprint. On each newer snapshot it uses the authoritative pilot state and replays commands newer than the applied sequence. The server uses the most recent input available each tick and can supersede older commands received in the same tick. After losing more than 30 commands of history the client shows authoritative motion until it receives an acknowledgement that covers the missing history. Damage, possession, projectiles and scores come from the host.

## Round state

The host appends a 32-bit round number and a one-byte active flag after the snapshot acknowledgement. A 64-bit event sequence follows and ends the packet. It is the event cursor at the beginning of the round. Round numbers start at 1. The owning lobby controller uses a local process interface.

A successful full or keep-score restart keeps the UDP endpoint and each connected player's ID and team. It increments the round number, reseats players at their starts, and resets the per-player input sequence. The input packet (kind 2) and join response (kind 4) end with their round number. Kind 6 carries the round number immediately after its packet kind. The host rejects inputs from other rounds. The client discards queued events and predicted commands when accepting a newer round, ignores prior-round packets, and resumes reliable events from the new round's event cursor. The host's packet tick continues increasing across rounds.

While a match is prepared, counting down or finished, the active flag is `0` and the server still exchanges snapshots and heartbeats. The client shows authoritative movement until the flag becomes `1`. The server only acknowledges input as applied when the simulation advances. Hosts and clients require matching wire versions.
