# Official Starter cosmetics

A cosmetic release combines player-facing designs and optional verified Windows assets. The Starter stores official data separately from local creations and manually selected weapon libraries. A player can create and keep designs without downloading the official catalog or having a sharing grant.

## Prepare a release

Use a clean checkout of the channel that will ship. Choose an increasing integer revision per channel. Start with [the design example](official_skins.example.json). Each permanent ID maps to a display name and one design. Keep IDs stable, including the target. Changing an ID or reusing it for a different item can misapply existing grants.

The command below builds a **local unsigned rehearsal**. It never publishes. Choose a fresh output directory outside Git, with at least 768 MiB free. Omit the inputs you are not releasing. The index is a complete snapshot and an omitted input disappears from the next active catalog.

```powershell
python tools/build_official_skins.py --channel test --revision 1 `
  --output E:/artifacts/skin-test-001 --unsigned `
  --designs docs/official_skins.example.json `
  --models E:/approved/picker --legacy E:/approved/picker `
  --champions E:/approved/champions --thumpers E:/approved/Weapons --materials E:/approved/SkinStudio `
  --world-materials E:/approved/WeaponSkinsWorld
```

- `--models` points to the directory containing `catalog.json` and `models/*.t3m`.
- `--legacy` points to a library containing a pinned `skins/` cook.
- `--champions` points to a library containing a pinned `ChampionWeaponSkins/` cook. Only include private or event packs if cleared for distribution.
- `--thumpers` points to a Weapons folder with `donald_thumper/Cooked/` and `afterburn/Cooked/`. Only those two pinned sets ship. Their wraps are selectable under Medium > Thumper on Windows. Local manifest edits cannot authorize additional cooked files.
- `--materials` points directly to the reviewed `SkinStudio/` cook. The Starter checks the exact inventory and hashes again before mounting it.
- `--world-materials` points at the reviewed WeaponSkinsWorld directory. Include it for third-person Light Spinfusor finishes, Champion weapons and the two Thumper wraps. Existing local weapon libraries can use this separate download. An absent or invalid cook leaves those weapons stock in third person.
- `--designs` accepts up to 128 official color and material recipes. For new designs using the common material, keep the approved material set in each complete release. A new or changed cooked asset requires an updated reviewed client pin.

The private rehearsal contains unsigned-payload.json and deduplicated file objects. A Starter will reject this unsigned payload. Each generation is limited to 768 entries and 512 MiB, with a 512 KiB signed envelope.

## Changing the material template

Use a separate UE 5.3 project with the reviewed private first-person projection
template at `/Game/Community/WeaponSkinsLocal/M_WeaponSkinBody`. Run
`tools/create_studio_materials.py` with the editor Python commandlet in that
project. It creates two materials in `/Game/Community/SkinStudio`. Build a
Windows SM5 loose cook with material shader sharing, Pak and IoStore disabled.
To isolate exactly these two packages use the following cook arguments.

```text
-run=Cook -TargetPlatform=Windows -CookSinglePackageNoRefs -Package=/Game/Community/SkinStudio/M_StudioFirst+/Game/Community/SkinStudio/M_StudioBody
```

Check the package count, shader warnings and the four output files. Refuse a
default-material fallback. Update the reviewed SHA-256 entries in
`skin_materials.py` for the new cook and test it in a separate local game
before release. Keep the binary assets and project outside source control.
Changing these hashes requires shipping updated Starter code before the
matching catalog. Both personal and official recipes use the same materials.

## Third-person weapon materials

Keep the existing first-person projection in the original library. Use a clean
copy of the private UE 5.3 project with the projected WeaponSkinsLocal,
ChampionWeaponSkins and CustomWeaponSkins packages under Content/Community.
Run the editor Python commandlet on tools/create_world_materials.py. It
removes the first-person projection, reconnects each Light Spinfusor instance
to its new parent, and keeps texture references in the original packs.

Cook only the 34 generated packages under /Game/Community/WeaponSkinsWorld.
Use the Windows settings above and pass the plus-separated package names
to -Package with -CookSinglePackageNoRefs. Include the 68 material files only.
Check the 14 base materials have World Position Offset disconnected. Recheck
the inventory digest in skin_materials.py before changing a client pin.

On Windows, compare stock, Moo Cow and Moo Cow Full Wrap on the same player
from behind and from the side. Check both hands, the chamber and the ammo
display. Switch back to first person, change weapons and return. Test the
shared finish on a separate player before rollout. Confirm a private Studio
design stays local and that revoking a sharing grant restores the remote
default. Check a Champion and a Thumper wrap during a camera change too.

## Signing and delivery

Ship the Studio code through the versioned Starter builders, starting with
`tools/build_client_release.py`. The legacy file-by-file updater cannot add these
modules. After that release, a new design using the existing reviewed materials
only needs a signed catalog update and matching host registration. Linux uses a
flat color sample. Native rendering needs separate platform qualification.

For an approved release, use a fresh output and replace `--unsigned` with `--certificate <thumbprint>` on the authorized signing workstation. The existing Starter signer uses the current user's certificate store. The builder verifies the result against the pinned Starter public key. It does not export a key, transfer any files, or change a server.

After approval, publish the immutable `skins/files/<sha256>` objects first, then the short-lived `skins/test.json` or `skins/stable.json` at the same keys on the existing content store. Keep old objects available for previous releases. Give channel indexes short cache lifetimes and renew them with a higher revision before the 90-day expiry. Check the channel and signed revision on a fresh profile. Verify the installed previews and finishes in a local game and with another player before promoting. The stable channel requires a separately signed stable index.

The Starter accepts only the configured store origins. It rejects redirects, invalid signatures, unexpected files, unknown cook inventories, cross-channel releases, older revisions and same-revision content changes. A failed transfer leaves the current signed catalog selected. Installed catalogs remain readable offline after the update window expires. A refresh verifies and repairs cached objects. Deploy a previous set of assets at a **higher revision** to roll back. The client retains one prior distinct asset set for reuse. Allow space for the active, prior and incoming sets.

## Server permissions

A design can include `"requiresGrant": true`, as in Ember in the example.
Everyone can preview the item and display it on its owner. Starter only equips
it on a compatible host that returns the official ID for this player. A missing
grant or a revocation leaves the selection saved and stops rendering it on the
owner. Leave this flag out for free personal use. A host can independently
require a grant to show those free items to others. Never mark a restricted
official ID free on the host. The bulk importer enforces this when reading
`requiresGrant` even if its default mode is free.

The catalog is public viewer data. Treat downloaded art and recipes as visible to everyone who receives them. No client-side secrecy or payment enforcement is implied. Host permissions control which designs other players see. The operator may import the identical reviewed design JSON on the backend with `python skin_entitlements.py --directory operator/direct-local import <file> grants` or use `free` for universally shareable items. Keep those choices separate from the player-created sharing policy. Explicitly remove retired IDs in the operator tool. A grant never sends arbitrary files to another player. The legacy Light Spinfusor retains its existing sharing behavior. Thumper wraps and Champion meshes stay local in both perspectives.

Run `python -m unittest test_official_skins` for bounded fetch, channel, rollback, cache and validation coverage. These tests simulate signature verification and network content. Actual signing, public release and gameplay require separate verification.
