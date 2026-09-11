import type { InstructionKind, InstructionSummary, MediaKind } from '@/api/instructions.api';
import type { BadgeTone } from '@/components/ui';
import { getRoleLabel, TRADE_GROUPS } from '@/lib/roles';
import type { StationKind } from '@/api/production.api';

/**
 * The words the instructions screens put on the codes the server sends.
 *
 * The server stores and answers English codes (`kind` process | safety |
 * quality | equipment, media photo | video | model3d); the Ukrainian lives
 * here and nowhere else, so the editor, the viewer and the station cannot
 * name one kind three ways.
 */
export const KIND_LABELS: Record<InstructionKind, string> = {
    process: 'Процес',
    safety: 'Безпека',
    quality: 'Якість',
    equipment: 'Обладнання',
};

/**
 * Safety is the one kind a worker must not scroll past, so it is the one that
 * carries a colour; the other three are neutral, because a colour on every
 * badge is a colour on none.
 */
export const KIND_TONES: Record<InstructionKind, BadgeTone> = {
    process: 'neutral',
    safety: 'warning',
    quality: 'neutral',
    equipment: 'neutral',
};

/** The server's own words for the three kinds of file (`KIND_WORD`), capitalised for a badge. */
export const MEDIA_KIND_LABELS: Record<MediaKind, string> = {
    photo: 'Фото',
    video: 'Відео',
    model3d: '3D-модель',
};

/**
 * A post as a worker reads it: the server's label when the list carries one,
 * else the shipped post map (`getRoleLabel`), which names every post a card
 * can hold and prints an unknown code as itself rather than nothing.
 */
export function postLabel(code: string, serverLabel?: string | null): string {
    return serverLabel || getRoleLabel(code);
}

/**
 * An article as a reader can name it.
 *
 * `serverName` is what the instruction list and single read carry — the
 * server joins the card's name for every reader, a worker's phone included,
 * since no route lists battery cards to an ordinary worker. `names` is the
 * battery list for a reader who may read it (the director's editor). The
 * card's number is the last resort, for a row whose card is gone.
 */
export function batteryLabel(
    batteryId: number,
    serverName?: string | null,
    names?: ReadonlyMap<number, string>,
): string {
    return serverName || names?.get(batteryId) || `Виріб №${batteryId}`;
}

/** The post codes an instruction list is grouped by, in the order they first appear. */
export function postsIn(items: readonly InstructionSummary[]): { code: string; label: string }[] {
    const seen = new Map<string, string>();
    for (const item of items) {
        if (item.spec_code !== null && !seen.has(item.spec_code)) {
            seen.set(item.spec_code, postLabel(item.spec_code, item.spec_label));
        }
    }
    return [...seen].map(([code, label]) => ({ code, label }));
}

/** The articles an instruction list is grouped by, in the order they first appear. */
export function batteriesIn(
    items: readonly InstructionSummary[],
    names?: ReadonlyMap<number, string>,
): { id: number; label: string }[] {
    const seen = new Map<number, string>();
    for (const item of items) {
        if (item.battery_id !== null && !seen.has(item.battery_id)) {
            seen.set(item.battery_id, batteryLabel(item.battery_id, item.battery_name, names));
        }
    }
    return [...seen].map(([id, label]) => ({ id, label }));
}

/**
 * The posts that work at a station of this kind — the station drawer shows
 * their instructions beside the current article's.
 *
 * Read off `TRADE_GROUPS`, the one place that says which posts do which trade,
 * rather than a second list here: welding is the welders (senior, ordinary
 * and trainee), soldering the solderers, assembly the assemblers. The testing
 * table has no post of its own in the dictionary («ВТК» is done by whoever the
 * foreman puts there), so it shows the article's instructions only.
 */
export function stationPostCodes(kind: StationKind | null): readonly string[] {
    const trade =
        kind === 'welding'
            ? 'WELDERS'
            : kind === 'soldering'
              ? 'SOLDERERS'
              : kind === 'assembly'
                ? 'ASSEMBLERS'
                : null;
    if (trade === null) return [];
    return TRADE_GROUPS.find((group) => group.key === trade)?.specs ?? [];
}
