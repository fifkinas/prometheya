// @vitest-environment node
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import jsQR from 'jsqr';
import { describe, expect, it } from 'vitest';

import { classifyScan } from '@/features/stations/scans';
import { decodeRgba } from './qrDecode';
import { readSerial, readTableCode } from './scannedCode';

/**
 * The fallback decoder on a real sticker, not a mock («П-10»).
 *
 * The fixture is the card the backend prints for table `s4_8`
 * (`services/workplace_qr.render_qr_card`, 1181 px), shrunk to 240 px the way
 * a phone frame is shrunk before the library reads it, and kept as grey
 * pixels (binary PGM) so the test needs no image library.
 */
const FIXTURE = join(process.cwd(), 'src/features/workplace/sticker-s4_8.fixture.pgm');

function readPgm(bytes: Buffer): { data: Uint8ClampedArray; width: number; height: number } {
    // "P5\n<w> <h>\n<max>\n" and then one byte per pixel.
    const header = /^P5\s+(\d+)\s+(\d+)\s+(\d+)\s/.exec(bytes.subarray(0, 64).toString('latin1'));
    if (!header?.[1] || !header[2]) throw new Error('not a binary PGM');
    const width = Number(header[1]);
    const height = Number(header[2]);
    const pixels = bytes.subarray(header[0].length);
    const data = new Uint8ClampedArray(width * height * 4);
    for (let i = 0; i < width * height; i += 1) {
        const grey = pixels[i] ?? 255;
        data[i * 4] = grey;
        data[i * 4 + 1] = grey;
        data[i * 4 + 2] = grey;
        data[i * 4 + 3] = 255;
    }
    return { data, width, height };
}

describe('decodeRgba', () => {
    it('reads the table’s own sticker, and the code comes out of it', () => {
        const { data, width, height } = readPgm(readFileSync(FIXTURE));

        const text = decodeRgba(jsQR, data, width, height);

        expect(text).toBe('https://svarog.net.ua/w/s4_8');
        expect(readTableCode(text ?? '')).toEqual({ code: 's4_8' });
    });

    // The two 30 × 20 labels a station scans («СК-6»), drawn by the backend's
    // own `render_items` at 8 dots a millimetre and kept dot for dot: the unit
    // label's tight layout (`unit_qr_items`, 5 dots a module) and the badge
    // (`badge_items`, 4 dots a module, a made-up code and name).
    it('reads the 30 × 20 unit label as a serial', () => {
        const { data, width, height } = readPgm(
            readFileSync(join(process.cwd(), 'src/features/workplace/unit-30x20.fixture.pgm')),
        );

        const text = decodeRgba(jsQR, data, width, height);

        expect(text).toBe('0000000174');
        expect(readSerial(text ?? '')).toEqual({ serial: '0000000174' });
        expect(classifyScan(text ?? '')).toEqual({ kind: 'serial', serial: '0000000174' });
    });

    it('reads the 30 × 20 badge as a badge', () => {
        const { data, width, height } = readPgm(
            readFileSync(join(process.cwd(), 'src/features/workplace/badge-30x20.fixture.pgm')),
        );

        const text = decodeRgba(jsQR, data, width, height);

        expect(text).toBe('4817302956184730295618473');
        expect(classifyScan(text ?? '').kind).toBe('badge');
    });

    it('answers null for a frame with no symbol in it', () => {
        const width = 64;
        const height = 64;
        const blank = new Uint8ClampedArray(width * height * 4).fill(255);

        expect(decodeRgba(jsQR, blank, width, height)).toBeNull();
    });
});
