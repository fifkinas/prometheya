import type { MeterTone } from '@/components/ui';

/**
 * The server's three states of a measured figure, and the colour each draws.
 *
 * Both the server load («К-N13») and the ElevenLabs quota («К-N14») come back
 * from the backend already judged — the thresholds live next to the code that
 * measures, and are tested there — so the panel only has to paint the verdict.
 * One map rather than a copy per card: two screens that answer the same
 * question answer it with the same code.
 */
export type LoadLevel = 'ok' | 'warning' | 'critical';

export const LEVEL_TONE: Record<LoadLevel, MeterTone> = {
    ok: 'success',
    warning: 'warning',
    critical: 'danger',
};
