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
 * `assembled` is the stage `create_units` stamps at the mint, so a unit
 * standing there means a label was printed and nothing else — nobody has yet
 * put it on a filled holder, and no scan records that they have («П-1»). It
 * read «Зібрано» until 19.09.2026, when the owner saw «ЗІБРАНО 13» over
 * thirteen printed stickers. The database literal is unchanged; the word is.
 */
export const UNIT_STAGE_LABELS: Record<UnitStage, string> = {
    assembled: 'Надруковано',
    welded: 'Зварено',
    soldered: 'Спаяно',
    ready: 'Готово',
    defect: 'Брак',
    scrapped: 'Списано',
};

export const EVENT_STAGE_LABELS: Record<EventStage, string> = {
    welded: 'Зварено',
    soldered: 'Спаяно',
    tested_ok: 'ВТК: готово',
    tested_defect: 'ВТК: брак',
    reprint: 'Передрук',
};

export const STATION_KIND_LABELS: Record<StationKind, string> = {
    assembly: 'Збірка',
    welding: 'Зварювання',
    soldering: 'Паяння',
    testing: 'ВТК',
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
