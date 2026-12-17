import type { WorkerRequest } from '@/api/payments.schema';

import { KIND_TITLES, filesCount, stateOf, type RequestState } from './requestWords';

const DOT: Record<RequestState, string> = {
    sent: 'bg-ink-subtle',
    read: 'bg-info',
    answered: 'bg-success',
};

/** «Надіслано 05.12 о 14:02» with its dot — the state is the words; the dot only repeats it. */
export function RequestStateLine({ request }: { request: WorkerRequest }) {
    const { state, words } = stateOf(request);
    return (
        <span className="flex items-center gap-2 text-xs font-semibold text-ink tnum">
            <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[state]}`} aria-hidden="true" />
            {words}
        </span>
    );
}

/** The files a row carries: the list of them on the floor, the count from home. */
function fileLine(request: WorkerRequest): string {
    const files = request.files ?? [];
    if (files.length > 0) {
        return filesCount(
            files.filter((f) => f.kind === 'photo').length,
            files.filter((f) => f.kind === 'video').length,
        );
    }
    const count = request.file_count ?? 0;
    return count > 0 ? `${count} ${count === 1 ? 'файл' : count < 5 ? 'файли' : 'файлів'}` : '';
}

interface OwnRequestListProps {
    requests: readonly WorkerRequest[];
    /** Opens a row; absent draws the rows as text (the home read). */
    onOpen?: (request: WorkerRequest) => void;
    /** «— відкриваються на заводі» after the files: the home door opens none (D3). */
    home?: boolean;
}

/**
 * The person's own «Звернення», newest first (D11a): the topic, at most two
 * lines of their own words, the files, and the state as a line (D8).
 */
export function OwnRequestList({ requests, onOpen, home = false }: OwnRequestListProps) {
    return (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {requests.map((request) => {
                const files = fileLine(request);
                const body = (
                    <>
                        <span className="text-sm font-semibold text-ink">
                            {KIND_TITLES[request.kind]}
                        </span>
                        {request.message && (
                            <span className="line-clamp-2 text-sm break-words text-ink-muted">
                                {request.message}
                            </span>
                        )}
                        {files && (
                            <span className="text-xs text-ink-muted">
                                {files}
                                {home && ' - відкриваються на заводі'}
                            </span>
                        )}
                        <RequestStateLine request={request} />
                        {home && request.status !== 'open' && request.resolution_comment && (
                            <span className="text-sm break-words text-ink">
                                {request.resolution_comment}
                            </span>
                        )}
                    </>
                );
                return (
                    <li key={request.id}>
                        {onOpen ? (
                            <button
                                type="button"
                                onClick={() => onOpen(request)}
                                className="flex min-h-[44px] w-full flex-col items-start gap-1 rounded-md border border-line bg-surface-raised/40 p-3 text-left hover:border-accent focus-visible:border-accent"
                            >
                                {body}
                            </button>
                        ) : (
                            <div className="flex flex-col items-start gap-1 rounded-md border border-line p-3">
                                {body}
                            </div>
                        )}
                    </li>
                );
            })}
        </ul>
    );
}
