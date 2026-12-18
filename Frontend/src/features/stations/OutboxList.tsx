import { AlertTriangle } from 'lucide-react';

import { plural } from '@/lib/plural';
import { serialForPeople } from '@/lib/serial';

import { heldWord, hmOf } from './outboxWords';
import { acknowledgeReplay, countText, outboxWarnText, replayText } from './scanOutbox';
import { StationButton } from './StationButton';
import { useOutbox } from './useOutbox';

/** How many held scans the list names one by one; the rest are a count. */
const ROWS_SHOWN = 5;

/**
 * «СК-56» (P-236a D1): the line that stays while this device holds
 * `OUTBOX_WARN_AT` scans or more: the words and a mark, never the colour
 * alone. Drawn in the header's strip and in the desk's notice line.
 */
export function OutboxWarnLine({ held, serverDown }: { held: number; serverDown: boolean }) {
    return (
        <p
            role="status"
            data-testid="outbox-warn"
            className="flex min-w-0 items-center gap-[1vmin] font-semibold text-warning"
        >
            <AlertTriangle aria-hidden="true" className="size-[1.2em] shrink-0" />
            <span className="min-w-0 truncate tnum">{outboxWarnText(held, serverDown)}</span>
        </p>
    );
}

/**
 * The scans this device still holds, and what became of the ones the flush
 * sent («СК-20»). Under the tile, because the tile shows one scan and a queue
 * is many: a refusal of a scan beeped twenty minutes ago must still be said
 * somewhere, never dropped in silence.
 *
 * «СК-56» (P-236a D5): one summary for the whole drain,
 * «прийнято N, відхилено M», and every refused row under it, newest first, in
 * a box that scrolls when they are many. It stays until «Прочитано»; the server keeps the
 * same refusals for the foreman. A short drain with nothing refused leaves no
 * summary behind (`scanOutbox.ts`, «The summary»).
 */
export default function OutboxList() {
    const { rows, refused, taken } = useOutbox();
    const summary = taken > 0 || refused.length > 0;
    if (rows.length === 0 && !summary) return null;
    const rest = rows.length - ROWS_SHOWN;

    return (
        <div className="flex flex-col gap-[0.5vmin] rounded-md px-[2vmin] py-[1vmin] text-st-body">
            {rows.length > 0 && (
                <div className="text-warning">
                    <p className="font-semibold">
                        {`На цьому пристрої ${plural(rows.length, 'чекає', 'чекають', 'чекають')} ${countText(rows.length)} ${plural(rows.length, 'скан', 'скани', 'сканів')}:`}
                    </p>
                    <ul>
                        {rows.slice(0, ROWS_SHOWN).map((row) => (
                            <li key={row.client_id} className="tnum">
                                {`${serialForPeople(row.serial)} · ${hmOf(row.scanned_at)} - ${heldWord(row)}`}
                            </li>
                        ))}
                    </ul>
                    {rest > 0 && <p>{`і ще ${rest}`}</p>}
                </div>
            )}
            {summary && (
                <section aria-label="Відправлено з черги" className="flex flex-col gap-[0.5vmin]">
                    <div className="flex flex-wrap items-center gap-[2vmin]">
                        <p
                            data-testid="outbox-replay"
                            className={`font-semibold tnum ${refused.length > 0 ? 'text-danger' : 'text-ink'}`}
                        >
                            {replayText(taken, refused.length)}
                        </p>
                        {rows.length === 0 && (
                            <StationButton size="header" onClick={acknowledgeReplay}>
                                Прочитано
                            </StationButton>
                        )}
                    </div>
                    {refused.length > 0 && (
                        <ul className="max-h-[30vmin] overflow-y-auto">
                            {refused.map((entry) => (
                                <li
                                    key={`${entry.serial}-${entry.at}`}
                                    className="font-semibold text-danger"
                                >
                                    {`${serialForPeople(entry.serial)} не прийнято (${hmOf(entry.at)}): ${entry.message}`}
                                </li>
                            ))}
                        </ul>
                    )}
                </section>
            )}
        </div>
    );
}
