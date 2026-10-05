import acceptedUrl from './sounds/scan-accepted.wav';
import refusedUrl from './sounds/scan-refused.wav';

/**
 * The station's own two tones, one per answer («СК-1», 05.10.2026).
 *
 * The scanner's beep says the symbol was decoded, never that the plant took
 * the pack: a refused scan beeps the same as an accepted one, and a welder
 * looking at the pack, not at the screen, hears no difference. These two say
 * the server's answer instead — two short rising pips around 1–1.6 kHz for an
 * accepted scan and a seated badge, two longer falling low tones for a refusal,
 * so the two cannot be confused over a fume extractor.
 *
 * Both files stay over Vite's 4 KiB inline limit (the test pins it): a smaller
 * asset becomes a `data:` URI, and the 443 CSP's `media-src 'self' blob:`
 * refuses those, so the tone would be lost on the plant and nowhere else.
 */
export type ScanSound = 'accepted' | 'refused';

const URLS: Record<ScanSound, string> = { accepted: acceptedUrl, refused: refusedUrl };

// One element per tone, made on first use and kept: the file is fetched once
// per page, and a scan every two seconds replays it from memory.
const players = new Map<ScanSound, HTMLAudioElement>();

export function playScanSound(sound: ScanSound): void {
    if (typeof Audio === 'undefined') return;
    let player = players.get(sound);
    if (!player) {
        player = new Audio(URLS[sound]);
        player.preload = 'auto';
        players.set(sound, player);
    }
    // A scan two seconds after the last one restarts the tone rather than
    // waiting for the previous one to end.
    player.currentTime = 0;
    try {
        // A browser started without `--autoplay-policy=no-user-gesture-required`
        // (or a Fully Kiosk with «Autoplay of media» off) refuses play before
        // the first touch. The screen's colour and sentence carry the answer
        // either way; the tone is the second channel, never the only one.
        void Promise.resolve(player.play()).catch(() => undefined);
    } catch {
        // An element that cannot play at all (no output device) — same reason.
    }
}
