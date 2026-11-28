import { useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import type { TableLabels } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';

/** The scanned rows asked per press of «Показати ще 50». */
export const TABLE_HISTORY_PAGE = 50;

/**
 * The pane's read («ДР-6», P-169): one query whose key carries how many
 * scanned rows are asked, so opening the fold is a new read and shutting it
 * stops asking for them. The open list stays on screen while the longer
 * answer is on its way (`keepPreviousData`).
 *
 * `live` is the pane being on screen: then it is read every half minute,
 * the station's own cadence. Shut, it is still read once — the toggle
 * stands whenever the table has a label (F1) — and again whenever a scan or
 * a print of this table invalidates `tableLabelsAll(where)`.
 */
export function useTableLabels(
    where: string,
    load: (history: number) => Promise<TableLabels>,
    live: boolean,
) {
    /** Pages of the scanned fold asked for; 0 while it is shut. */
    const [pages, setPages] = useState(0);
    const history = live ? pages * TABLE_HISTORY_PAGE : 0;
    const query = useQuery({
        queryKey: productionKeys.tableLabels(where, history),
        queryFn: () => load(history),
        placeholderData: keepPreviousData,
        refetchInterval: live ? 30_000 : false,
    });
    return { where, query, pages, setPages, history };
}

export type TableLabelsControl = ReturnType<typeof useTableLabels>;
