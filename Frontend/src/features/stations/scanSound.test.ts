import { statSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * jsdom has no media pipeline; this stands in for the element so the test can
 * count what the station asked of it (the VoicePicker idiom).
 */
class FakePlayer {
    static made: FakePlayer[] = [];
    static refuse = false;
    src: string;
    preload = '';
    currentTime = 0;
    played = 0;

    constructor(src: string) {
        this.src = src;
        FakePlayer.made.push(this);
    }

    play() {
        this.played += 1;
        return FakePlayer.refuse
            ? Promise.reject(new DOMException('no gesture', 'NotAllowedError'))
            : Promise.resolve();
    }
}

// The players are kept per page, so each test loads the module afresh.
async function load() {
    vi.resetModules();
    return import('./scanSound');
}

beforeEach(() => {
    FakePlayer.made = [];
    FakePlayer.refuse = false;
    vi.stubGlobal('Audio', FakePlayer);
});

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('playScanSound («СК-1»)', () => {
    it('plays each tone from its own file and keeps the element for the next scan', async () => {
        const { playScanSound } = await load();

        playScanSound('accepted');
        const [player] = FakePlayer.made;
        if (!player) throw new Error('no player was made');
        expect(player.src).toMatch(/scan-accepted\.wav$/);
        expect(player.preload).toBe('auto');

        player.currentTime = 0.08;
        playScanSound('accepted');
        expect(FakePlayer.made).toHaveLength(1);
        expect(player.played).toBe(2);
        // A scan two seconds after the last restarts the tone from its start.
        expect(player.currentTime).toBe(0);

        playScanSound('refused');
        expect(FakePlayer.made).toHaveLength(2);
        expect(FakePlayer.made[1]?.src).toMatch(/scan-refused\.wav$/);
    });

    it('swallows a browser that refuses to play before the first touch', async () => {
        const { playScanSound } = await load();
        FakePlayer.refuse = true;

        expect(() => playScanSound('refused')).not.toThrow();
        // The rejection is handled, so nothing reaches the unhandled hook.
        await Promise.resolve();
        expect(FakePlayer.made[0]?.played).toBe(1);
    });

    it('keeps both files over the 4 KiB Vite would inline as a data: URI', () => {
        // The 443 CSP's `media-src 'self' blob:` refuses data: URIs, so an
        // inlined tone would play on a laptop and never on the plant.
        for (const name of ['scan-accepted.wav', 'scan-refused.wav']) {
            const size = statSync(join(process.cwd(), 'src/features/stations/sounds', name)).size;
            expect(size, name).toBeGreaterThan(4096);
        }
    });
});
