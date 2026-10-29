/**
 * What the identity block holds while a card is being built, and what it spells.
 *
 * A module of its own rather than three more exports out of `ArticleBuilder.tsx`,
 * for the reason `lib/plural.ts` is one: a file that exports anything but
 * components loses fast refresh, and the answer to that is a module rather than
 * a second copy of the rule wherever it is needed. The card modal above the
 * builder reads exactly these functions — the name for the payload and for the
 * label preview, the parts and the cell for the derived label lines — and
 * computing them twice is how a builder and a payload come to disagree about
 * what is being saved.
 *
 * The grammar itself is not here. `batteries/article.ts` owns `compose`,
 * `parse` and `resolve`; this is only the shape a half-typed answer has before
 * any of the three can be asked anything.
 */

import {
    byTheScheme,
    compose,
    nextFreeRevision,
    normaliseName,
    parse,
    type ArticleParts,
} from '@/features/control-panel/sections/batteries/article';
import type { BatteryCell } from '@/api/director.api';

/** What the identity block holds while a card is being built. */
export interface ArticleDraft {
    /** Carried as typed text, so a half-typed count is never NaN. */
    series: string;
    parallel: string;
    /** A `battery_cells.code`, which brings the form factor with it. */
    cellCode: string;
    revision: string;
    /**
     * Whether the revision on screen is a choice or the offer.
     *
     * Until it is touched `revision` is not read at all: `revisionOf()` answers
     * with `nextFreeRevision`, which follows S, P and the cell as they change —
     * that is the whole of «types S and P, picks a cell, saves, under a
     * minute». The flag is what stops that offer from overwriting a revision
     * the director typed on purpose.
     */
    revisionTouched: boolean;
    /**
     * The article field as typed, read only while `nameTouched`.
     *
     * Since «Ж-1e» (the owner, 28.10.2026) the article is any text and the
     * parts are the card's own fields beside it:
     * «PRO-6S3P-21700-EVE50E-01 (стрлк)»
     * is a card whose parts are those of -01. Carried raw, spaces and all, so
     * the field never jumps under the cursor; `normaliseName` settles it when
     * it is read.
     */
    name: string;
    /**
     * Whether the article was typed or follows the parts.
     *
     * The same pattern as `revisionTouched`: untouched, the field shows what S,
     * P, the cell and the revision compose, and keeps up while they change.
     * «Скласти за схемою» clears it.
     */
    nameTouched: boolean;
}

/** A blank identity: what «Нова батарея» opens on. */
export const emptyArticleDraft = (): ArticleDraft => ({
    series: '',
    parallel: '',
    cellCode: '',
    revision: '',
    revisionTouched: false,
    name: '',
    nameTouched: false,
});

/** What the draft spells, and what the rest of the card reads off it. */
export interface DraftArticle {
    /** What would be stored as `name`, or «» while the identity is incomplete. */
    name: string;
    /**
     * The five identity columns, or null.
     *
     * Null is not a failure: a card named by hand and a card naming a cell the
     * directory has never heard of both save with five NULL parts, which is
     * exactly what `_apply_article` writes on the other side. What such a card
     * loses is the derived label lines and its manufacturer tag on the tablet.
     */
    parts: ArticleParts | null;
    /** The directory row the parts name, when there is one. */
    cell: BatteryCell | null;
    /** What the parts compose — what «Скласти за схемою» would write; «» while incomplete. */
    composed: string;
    /**
     * «За схемою»: the name is spelled by the scheme and is what the parts
     * spell. False is «Не за схемою — дозволено», a note and never a refusal.
     */
    byScheme: boolean;
}

/** Digits only, at most two, never a leading zero — «PRO-06S3P-…» is not one. */
export const twoDigits = (raw: string): string =>
    raw.replace(/\D/g, '').replace(/^0+/, '').slice(0, 2);

/** The revision as an article spells it: two digits, «01» and not «1». */
export const pad2 = (value: number): string => String(value).padStart(2, '0');

/**
 * The revision this draft is actually on: the typed one, or the offer.
 *
 * One function and not two readings, because the two disagreeing is a card that
 * shows «01» in its revision box and composes no article at all — which is what
 * it did until 07.09.2026, leaving «Зберегти» to send an empty name after the
 * director had answered every question on the screen. The offer is computed and
 * never mirrored into the draft: it has to follow S, P and the cell while they
 * are still being typed, and a copy in state would always be one keystroke
 * behind what it describes.
 */
export function revisionOf(
    draft: ArticleDraft,
    cell: BatteryCell | null,
    names: readonly string[],
): number | null {
    if (draft.revisionTouched) return Number(draft.revision) || null;
    if (cell === null || !Number(draft.series) || !Number(draft.parallel)) return null;
    return nextFreeRevision(names, {
        cells_series: Number(draft.series),
        cells_parallel: Number(draft.parallel),
        form_factor: cell.form_factor,
        cell_code: cell.code,
    });
}

/**
 * The article a draft spells, resolved against the cell directory.
 *
 * `names` is the catalogue, and it is here for the revision alone: an untouched
 * revision box is an offer, and the offer is «the lowest one this combination
 * has not used».
 *
 * The parts are what the four builder fields hold, whatever the name says —
 * they travel in the payload and the server keeps them as given. Only when the
 * fields are incomplete does a typed name spelled by the scheme supply them,
 * which is exactly what `_apply_article` does with a request that carries none.
 */
export function draftArticle(
    draft: ArticleDraft,
    cells: BatteryCell[],
    names: readonly string[],
): DraftArticle {
    const cell = cells.find((row) => row.code === draft.cellCode) ?? null;
    const series = Number(draft.series);
    const parallel = Number(draft.parallel);
    const revision = revisionOf(draft, cell, names);
    const parts: ArticleParts | null =
        cell === null || !series || !parallel || revision === null
            ? null
            : {
                  cells_series: series,
                  cells_parallel: parallel,
                  // The form factor is a property of the CELL, snapshotted onto
                  // the card: nobody types it here, so two cards built on one
                  // cell cannot disagree about what shape it is.
                  form_factor: cell.form_factor,
                  cell_code: cell.code,
                  revision,
              };
    const composed = parts ? compose(parts) : '';

    if (!draft.nameTouched) {
        return { name: composed, parts, cell, composed, byScheme: composed !== '' };
    }

    const name = normaliseName(draft.name);
    if (parts !== null) {
        return { name, parts, cell, composed, byScheme: name === composed };
    }
    // `parse` and not `resolve`: this is what will be STORED, and the strict
    // reader is the one the server links a stored name with. A name ending
    // «-001» is legible — the builder offers to read it — and is still not the
    // scheme's spelling, so it saves with five NULL parts.
    const read = parse(name);
    const readCell = (read && cells.find((row) => row.code === read.cell_code)) || null;
    return {
        name,
        parts: readCell ? read : null,
        cell: readCell,
        composed,
        byScheme: byTheScheme(name),
    };
}
