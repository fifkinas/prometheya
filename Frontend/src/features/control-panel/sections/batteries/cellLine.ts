import type { ComponentRow } from '@/features/control-panel/sections/batteries/cardDraft';

/**
 * The card's cells line («Ж-10», P-184 E4): what the article says about its
 * cells and whether the cell model is bought onto a shelf. The server counts
 * «that material × S·P» among the card's needs by itself; nothing is stored.
 */
export interface CellLine {
    /** The cell code of the article, «EVE50E». */
    code: string;
    series: number;
    parallel: number;
    /** The cell model's «Матеріал складу», or null when it is not linked. */
    materialId: number | null;
}

/** Whether the cells line counts by itself: linked, and no typed line for that shelf. */
export function derivedCellsShown(
    cellLine: CellLine | null | undefined,
    rows: ComponentRow[],
): boolean {
    const materialId = cellLine?.materialId ?? null;
    return materialId !== null && !rows.some((row) => row.material_id === materialId);
}
