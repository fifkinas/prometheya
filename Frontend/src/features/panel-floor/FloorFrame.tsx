import type { ReactNode } from 'react';

import type { FloorLive } from '@/api/floor.api';
import { Skeleton } from '@/components/ui';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { CardNote, RetryButton } from '@/features/panel-overview/parts';

import { useFloorLive } from './useFloorLive';

/**
 * What each of the partner's parts stands in («ЗВ-4»): the one read, its
 * skeleton while it comes, the failure in words with a retry, and «станом на»
 * with the time the answer was made — a stale answer after a failed poll says
 * so instead of passing for now.
 */
export default function FloorFrame({
    testId,
    children,
}: {
    testId: string;
    children: (data: FloorLive) => ReactNode;
}) {
    const live = useFloorLive();
    if (live.isPending) {
        return (
            <div data-testid={testId} className="flex flex-col gap-3">
                <Skeleton lines={4} className="h-16 w-full" />
            </div>
        );
    }
    if (!live.data) {
        return (
            <div
                data-testid={testId}
                className="flex flex-col gap-2 rounded-lg border border-line bg-surface pt-3"
            >
                <CardNote tone="danger">Сервер не відповів: цех не прочитано.</CardNote>
                <RetryButton onClick={() => void live.refetch()} />
            </div>
        );
    }
    const asOf = kyivClock(live.data.as_of);
    return (
        <div data-testid={testId} className="flex flex-col gap-3">
            <p className="m-0 text-[13px] text-ink-muted tabular-nums">
                станом на {asOf}
                {live.isError && (
                    <span className="ml-2 font-semibold text-warning">
                        Сервер не відповів - показано дані на {asOf}
                    </span>
                )}
            </p>
            {children(live.data)}
        </div>
    );
}
