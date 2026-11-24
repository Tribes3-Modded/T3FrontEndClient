# Clan Wars Rust UDP protocol

The standalone Rust host and Unreal test client use version 5 of the Clan Wars UDP protocol. The Rust crate owns the codec. Unreal stages the matching `tribes_rust` library and its C header from the backend checkout. The library, host and adapter are built together for this prototype.

## Input acknowledgements

The five-byte header is ASCII `T3RS` followed by `0x05`. Each packet has a one-byte kind after the header. Multibyte values are little-endian. Packets fit within 1,200 bytes.

The host sends kind 5 at 20 Hz after stepping its 60 Hz simulation. Each recipient gets the same authoritative snapshot data followed by its own acknowledgement. The acknowledgement ends the packet. A byte of `0` means no input has been applied. A byte of `1` is followed by the last applied input sequence as a `u32`. Zero is a valid sequence after wrap. Other tags are invalid. The match-event acknowledgement remains part of the client input packet and tracks a separate reliable event stream.

The client predicts its own motion with the shared Rust movement function after validating the map fingerprint. On each newer snapshot it uses the authoritative pilot state and replays commands newer than the applied sequence. The server uses the most recent input available each tick and can supersede older commands received in the same tick. After losing more than 30 commands of history the client shows authoritative motion until it receives an acknowledgement that covers the missing history. Damage, possession, projectiles and scores come from the host.
