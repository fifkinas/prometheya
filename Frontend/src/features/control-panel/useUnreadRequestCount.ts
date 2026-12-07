import { useQuery } from '@tanstack/react-query';

import type { WorkerRequestsBoard } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { workerRequestsQuery } from '@/features/panel/queries/director';
import { isWritten } from '@/features/requests/requestWords';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

/**
 * How many «Звернення» wait unread, for the menu's «нове» mark («ЗК-4», P-180
 * D8).
 *
 * Exactly the rows the office card marks «Прочитано» when it is opened: an
 * open written request (`pay`, `other`, `bug`) nobody has opened yet. The old
 * pay asks (`payout`, `raise`, `dispute`) carry their presses on the line and
 * are never opened, so they are never «seen» — counting them would light a
 * mark nothing on the card can put out.
 */
export function countUnread(board: WorkerRequestsBoard): number {
    return board.open.filter(
        (request) => request.status === 'open' && !request.seen_at && isWritten(request.kind),
    ).length;
}

/**
 * The card's own read and key (`workerRequestsQuery`), so the mark and the
 * card are one request and can never disagree; the same 120 s poll and the
 * same dashboard signal. The mark goes out when the last unread row is opened
 * — the card's «seen» refreshes this key — never by visiting the section.
 * `enabled` false answers 0 and asks the server nothing: somebody who reads
 * none of the three parts has no card and no mark.
 */
export function useUnreadRequestCount(enabled: boolean): number {
    const { data } = useQuery({ ...workerRequestsQuery(), enabled, select: countUnread });
    useDashboardChannel(directorKeys.workerRequests(), enabled);
    return enabled ? (data ?? 0) : 0;
}
