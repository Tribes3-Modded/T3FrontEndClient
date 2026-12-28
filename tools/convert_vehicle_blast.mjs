// Rebuild the two Starter textures from the team's Longwater generators.
// Node 22.2+  |  node tools/convert_vehicle_blast.mjs <TheSill/Saved/VFX>
// The release already carries the PNGs. No editor or Longwater install at runtime.
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { crc32, deflateSync } from 'node:zlib';

const input = process.argv[2];
if (!input || process.argv.length !== 3) throw Error('Expected one path to TheSill/Saved/VFX');

function read(name, digest) {
    const file = readFileSync(join(input, name));
    // Uncompressed 2048-square BGRA, top-left origin with eight straight alpha bits.
    if (file.length !== 18 + 2048 * 2048 * 4 ||
        file.toString('hex', 0, 18) !== '000002000000000000000000000800082028' ||
        createHash('sha256').update(file).digest('hex') !== digest)
        throw Error('Unexpected Longwater source: ' + name);
    return file.subarray(18);
}

// Average each 2x2 block in linear light, weighted by opacity. Preserve the
// generators' colour bleed even in transparent blocks for bilinear sampling.
const linear = Array.from({ length: 256 }, (_, i) => {
    const v = i / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
});
function srgb(v) {
    return Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055));
}

function chunk(name, data) {
    const out = Buffer.alloc(data.length + 12);
    out.writeUInt32BE(data.length);
    out.write(name, 4);
    data.copy(out, 8);
    out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4);
    return out;
}

function atlas(source, grid, cells) {
    const cols = Math.sqrt(cells.length);
    const tile = 1024 / grid;
    const size = cols * tile;
    const stride = size * 4 + 1;
    const rows = Buffer.alloc(size * stride);
    for (let y = 0; y < size; y++) {
        let p = y * stride;
        rows[p++] = 1; // PNG Sub filter, applied right-to-left after each row
        for (let x = 0; x < size; x++) {
            const cell = cells[Math.floor(y / tile) * cols + Math.floor(x / tile)];
            const sx = (cell % grid) * tile + x % tile;
            const sy = Math.floor(cell / grid) * tile + y % tile;
            const start = (sy * 2048 + sx) * 8;
            const offsets = [start, start + 4, start + 8192, start + 8196];
            let alpha = 0;
            for (const i of offsets) alpha += source[i + 3];
            for (let c = 2; c >= 0; c--) {
                let sum = 0;
                for (const i of offsets) sum += linear[source[i + c]] * (alpha ? source[i + 3] : 1);
                rows[p++] = srgb(sum / (alpha || 4));
            }
            // The 5.3 translucent pass needs a soft edge on the additive source glint.
            if (grid === 4 && cell === 7) {
                const r = Math.hypot(x % tile + 0.5 - tile / 2, y % tile + 0.5 - tile / 2);
                const f = Math.max(0, Math.min(1, (tile / 2 - 2 - r) / 46));
                alpha *= f * f * (3 - 2 * f);
            }
            rows[p++] = Math.round(alpha / 4);
        }
        for (let i = p - 1; i >= y * stride + 5; i--) rows[i] -= rows[i - 4];
    }
    const header = Buffer.alloc(13);
    header.writeUInt32BE(size, 0);
    header.writeUInt32BE(size, 4);
    header[8] = 8;
    header[9] = 6; // RGBA
    return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', header),
        chunk('sRGB', Buffer.of(0)), chunk('IDAT', deflateSync(rows, { level: 9 })), chunk('IEND', Buffer.alloc(0))]);
}

// BuildBlastAtlas.py and BuildImpactAtlas.py produce these two source sheets.
const blast = read('Blast.tga', '8b29895afde2cf9afede3af61502c3146804afeb31fe66bf6b179fbed00d9f4c');
const impact = read('Impact.tga', '3dba4b3c4e7cf0e3a7c050f62923a24bb68896aea8de02e7ccc2ea68d4d2f190');
const fire = atlas(blast, 8, Array.from({ length: 64 }, (_, i) => i));
const plume = atlas(impact, 4, [5, 6, 7, 14]); // Smoke, shock collar, glint, ignition
if (Math.max(fire.length, plume.length) >= 2 * 1024 * 1024) throw Error('Atlas exceeds source size limit');
writeFileSync(new URL('../runtime-fixes/vehicle_blast.png', import.meta.url), fire);
writeFileSync(new URL('../runtime-fixes/vehicle_plume.png', import.meta.url), plume);
