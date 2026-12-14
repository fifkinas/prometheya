import { useCallback } from 'react';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';

import { radioStatusQuery } from './queries/audio';
import { devicesQuery } from './queries/devices';
import { actionLogsQuery, batteriesQuery, cellsQuery } from './queries/director';
import { instructionsListQuery } from './queries/instructions';
import { ordersListQuery } from './queries/orders';
import { shipmentsQuery } from './queries/shipments';
import { postDictionaryQuery, printersQuery } from './queries/staff';
import type { OpenTab } from './sections';

let boardChunk: Promise<typeof import('@/features/personnel/PersonnelBoard')> | null = null;

/**
 * «Розподіл»'s chunk — the heaviest screen of the panel, the one tab that is
 * lazy. One promise for the prefetch and for `lazy()` alike, so the press
 * finds the very import the hover started. A failed import is forgotten, so
 * the next approach or press asks again instead of failing for good.
 */
export function loadPersonnelBoard() {
    boardChunk ??= import('@/features/personnel/PersonnelBoard').catch((error: unknown) => {
        boardChunk = null;
        throw error;
    });
    return boardChunk;
}

/** What one tab needs before it is drawn: its chunk, its main read. */
interface TabNeeds {
    chunk?: () => Promise<unknown>;
    /** `open`: the parts of the tab this session opens — a shut part asks for nothing. */
    read?: (client: QueryClient, open: readonly string[]) => Promise<void> | undefined;
}

/**
 * The tabs whose main read has one fixed shape (`queries/`), and the one
 * lazy chunk. A tab missing here is drawn from what the panel already holds
 * (the director's read: «Огляд», «Список», «Склад» …) or reads by a date the
 * screen picks itself — a guess at that date would be a request for nothing.
 *
 * `prefetchQuery` asks only when the entry is older than the client's
 * `staleTime` (30 s, `main.tsx`): a pointer wandering over the row sends
 * nothing new, and the screen then mounts on a fresh entry and does not ask
 * again.
 */
const NEEDS: Readonly<Record<string, TabNeeds>> = {
    'people/board': { chunk: loadPersonnelBoard },
    'people/posts': { read: (client) => client.prefetchQuery(postDictionaryQuery()) },
    'production/orders': { read: (client) => client.prefetchQuery(ordersListQuery('placed')) },
    'production/shipments': { read: (client) => client.prefetchInfiniteQuery(shipmentsQuery()) },
    'catalog/batteries': { read: (client) => client.prefetchQuery(batteriesQuery()) },
    'catalog/cells': { read: (client) => client.prefetchQuery(cellsQuery()) },
    'catalog/instructions': { read: (client) => client.prefetchQuery(instructionsListQuery()) },
    'system/devices': {
        read: (client, open) =>
            open.includes('devices') ? client.prefetchQuery(devicesQuery()) : undefined,
    },
    'system/printers': {
        read: (client, open) =>
            open.includes('printers') ? client.prefetchQuery(printersQuery()) : undefined,
    },
    'system/sound': { read: (client) => client.prefetchQuery(radioStatusQuery()) },
    'security/journal': { read: (client) => client.prefetchQuery(actionLogsQuery()) },
};

/** Does the panel prefetch anything for this tab (for the tests and the docs). */
export function prefetchesFor(section: string, tab: string): { chunk: boolean; read: boolean } {
    const needs = NEEDS[`${section}/${tab}`];
    return { chunk: Boolean(needs?.chunk), read: Boolean(needs?.read) };
}

/**
 * Start what a tab will need the moment it is approached («Р-27i», m2) — the
 * pointer over its tab, its rail item or its dock item, focus on it, a finger
 * touching it — so the press finds the chunk loaded and the read answered.
 * Only tabs this session opens are ever handed here.
 */
export function usePanelPrefetch(): (section: string, tab: OpenTab) => void {
    const client = useQueryClient();
    return useCallback(
        (section: string, tab: OpenTab) => {
            const needs = NEEDS[`${section}/${tab.key}`];
            if (!needs) return;
            // A failed prefetch is not an error anybody sees: the press reads
            // again and the screen says what happened.
            needs.chunk?.().catch(() => undefined);
            void needs.read?.(client, tab.open);
        },
        [client],
    );
}
