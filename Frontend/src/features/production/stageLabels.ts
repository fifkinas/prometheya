import type { EventStage, StationKind, UnitStage } from '@/api/production.api';

/**
 * The Ukrainian words for the production codes (batch «З», 11.09.2026).
 *
 * The server speaks English codes and never Ukrainian; this file is the only
 * place a code becomes a word, so a station, the dashboard and the worker's
 * page cannot call one stage by two names. The words are copied from the
 * batch contract and change there first.
 *
 * `Record<…>` over the zod enums is what keeps the lists complete: a stage
 * added to the schema and forgotten here is a type error, not a blank cell on
 * the shop floor.
 */

/**
 * Paper and packs, told apart by the word («П-1» + «П-8», 20.09.2026).
 *
 * A minted serial now stands at `printed` and nothing else: a label came
 * off the roll and nobody has put it on a filled holder yet. `assembled` is
 * the assembly bench having scanned one, so «Зібрано» is back to meaning
 * what it says — it had to be taken off the mint stage on 19.09.2026, when
 * the owner read «ЗІБРАНО 13» over thirteen printed stickers. `discarded`
 * is paper somebody threw away; the number survives, and no bench takes it.
 */
export const UNIT_STAGE_LABELS: Record<UnitStage, string> = {
    printed: 'Надруковано',
    assembled: 'Зібрано',
    welded: 'Зварено',
    soldered: 'Спаяно',
    ready: 'Готово',
    packed: 'Упаковано',
    defect: 'Брак',
    scrapped: 'Списано',
    discarded: 'Викинуто',
};

// `printed` and `discarded` are missing here on purpose: nobody scans a
// blank, and nobody scans a label in the bin. Both are stages a unit can
// stand at, never events a bench recorded.
export const EVENT_STAGE_LABELS: Record<EventStage, string> = {
    assembled: 'Зібрано',
    welded: 'Зварено',
    soldered: 'Спаяно',
    tested_ok: 'ВТК: готово',
    tested_defect: 'ВТК: брак',
    reprint: 'Передрук',
    packed: 'Упаковано',
};

export const STATION_KIND_LABELS: Record<StationKind, string> = {
    assembly: 'Збірка',
    welding: 'Зварювання',
    soldering: 'Паяння',
    testing: 'ВТК',
    packing: 'Пакування',
};

function lookup(labels: Record<string, string>, code: string): string | undefined {
    return Object.prototype.hasOwnProperty.call(labels, code) ? labels[code] : undefined;
}

/**
 * The word for where a unit stands.
 *
 * Takes a plain string because validation is report-only: a code this build
 * has not heard of still reaches the screen, and the raw code is a more honest
 * thing to draw than an empty cell — the drift is already on its way to Sentry.
 */
export function unitStageLabel(code: string): string {
    return lookup(UNIT_STAGE_LABELS, code) ?? code;
}

/** The word for what one scan recorded. Unknown codes come back as themselves. */
export function eventStageLabel(code: string): string {
    return lookup(EVENT_STAGE_LABELS, code) ?? code;
}

/**
 * The word for what a table is for, or null for a table that scans no stage.
 *
 * Null rather than an invented word: such a table is named by its own
 * `label_uk`, which is what the caller should draw in its place.
 */
export function stationKindLabel(kind: string | null | undefined): string | null {
    if (kind == null) return null;
    return lookup(STATION_KIND_LABELS, kind) ?? kind;
}
