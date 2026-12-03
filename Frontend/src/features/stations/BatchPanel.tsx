import { useLayoutEffect, useRef, useState } from 'react';

import type { BatchLabelState, StationBatch } from '@/api/production.api';
import { shortSerial } from '@/lib/serial';

import { STATION_SCROLL } from './stationStyles';

/** Up to this many rows the tiles carry their numbers; a bigger run is drawn as slots. */
const NUMBERED_ROWS = 4;

/** The tile's number: the short serial's last four digits, which is what differs inside a run. */
function tileNumber(serial: string): string {
    const short = shortSerial(serial);
    return short.length > 4 ? short.slice(-4) : short;
}

const STATE_WORD: Record<BatchLabelState, string> = {
    scanned: 'відскановано',
    waiting: 'чекає сканування',
    refused: 'відмова',
};

/**
 * «Що надруковано»: the table's last print job as a row of tiles («Р-27»,
 * pass 1; concept B's panel on the approved picture S2).
 *
 * One tile per label, in scan order: a scanned label fills with the ok
 * colour, a refused one with the bad colour, a waiting one stays a dashed
 * slot. The fill of a scanned tile is half as opaque as on the picture — the
 * owner's note on the clip (07.11.2026): the green too loud, the red right.
 * A tile that changes state while the screen is up fills left to right
 * (`.batch-fill`, 240 ms; a step under reduced motion); the tiles already
 * filled when the page opens are drawn filled.
 *
 * The heading is one row (the owner's note: «Партія …» on one line), so its
 * words are the short ones. «Р-27s» (P-176 D8): where one row cannot hold
 * them, it wraps between its parts — the first thing on the station screen to
 * give way — rather than cutting the count that says what is still waiting.
 *
 * «Р-27t» (P-178): while the confirm card is open the tiles give it their
 * height (`st-short`) and the heading stays — up to a quarter of the column
 * is the card's third check row. The grid is closed, not removed, so it comes
 * back scrolled where it was.
 */
export default function BatchPanel({ batch }: { batch: StationBatch | null | undefined }) {
    // The run as last drawn, and the states it had then: a tile whose state
    // differs from it is the one that just changed. React's «information
    // from previous renders» pattern, so no ref is read during render.
    const [shown, setShown] = useState(batch);
    const [previous, setPrevious] = useState<Map<string, BatchLabelState> | null>(null);
    const grid = useRef<HTMLOListElement | null>(null);
    // The tile of the latest answer, by its place in the print order.
    let latest = -1;
    batch?.labels.forEach((label, index) => {
        if (label.state !== 'waiting') latest = index;
    });
    const latestLabel = batch?.labels[latest];
    const latestKey = latestLabel ? `${latestLabel.serial}:${latestLabel.state}` : '';
    // «Р-27»: a long run scrolls inside the capped panel, and the latest
    // answer stays in sight there — the grid's own scroller is moved, never
    // the page, and at once (the house rule: native scroll, nothing smooth).
    useLayoutEffect(() => {
        const box = grid.current;
        if (!box || latest < 0) return;
        const tile = box.children[latest] as HTMLElement | undefined;
        if (!tile) return;
        const top =
            tile.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
        const bottom = top + tile.getBoundingClientRect().height;
        if (top < box.scrollTop) box.scrollTop = top;
        else if (bottom > box.scrollTop + box.clientHeight)
            box.scrollTop = bottom - box.clientHeight;
        // eslint-disable-next-line react-hooks/exhaustive-deps -- the key names the tile
    }, [latestKey]);
    if (batch !== shown) {
        setShown(batch);
        setPrevious(
            shown ? new Map(shown.labels.map((label) => [label.serial, label.state])) : null,
        );
    }

    if (!batch) {
        return (
            <section
                aria-label="Остання партія етикеток"
                className="shrink-0 rounded-md border border-line bg-surface-raised px-[1.4vmin] py-[1.2vmin] text-st-body text-ink-muted st-tight:group-has-data-[run-confirm]/station:py-[4px]"
            >
                Сьогодні цей стіл ще не друкував етикеток
            </section>
        );
    }

    const rows = Math.ceil(batch.labels.length / 10);
    const numbered = rows <= NUMBERED_ROWS;
    const running = batch.waiting > 0;

    return (
        <section
            aria-label="Остання партія етикеток"
            data-testid="station-batch"
            className="flex max-h-[26%] min-h-0 shrink-0 flex-col gap-[1vmin] rounded-md border border-line bg-surface-raised px-[1.4vmin] pt-[1.2vmin] pb-[1.4vmin] st-tight:group-has-data-[run-confirm]/station:gap-0 st-tight:group-has-data-[run-confirm]/station:py-[4px]"
        >
            <p
                data-testid="station-batch-heading"
                className="flex min-w-0 shrink-0 flex-wrap items-baseline gap-x-[1.2vmin] text-st-body tnum [&>*]:whitespace-nowrap"
            >
                <b className="font-bold text-ink">{`Партія ${batch.printed}`}</b>
                <span className="text-ink-muted">
                    {'· відскановано '}
                    <b className="font-bold text-batch-ok">{batch.scanned}</b>
                </span>
                {batch.refused > 0 && (
                    <span className="text-ink-muted">
                        {'· відмова '}
                        <b className="font-bold text-batch-bad">{batch.refused}</b>
                    </span>
                )}
                <span className="text-ink-muted">
                    {'· чекають '}
                    <b className="font-bold text-ink">{batch.waiting}</b>
                </span>
                <span className="ml-auto text-st-small text-ink-subtle">{batch.printed_at}</span>
            </p>
            <ol
                ref={grid}
                data-testid="station-batch-grid"
                aria-label="Етикетки партії в порядку сканування"
                className={`grid min-h-0 grid-cols-10 gap-[0.7vmin] st-short:max-h-0 ${STATION_SCROLL}`}
            >
                {batch.labels.map((label, index) => {
                    const fresh =
                        previous !== null &&
                        label.state !== 'waiting' &&
                        previous.get(label.serial) !== label.state;
                    const filled = label.state !== 'waiting';
                    return (
                        <li
                            key={label.serial}
                            aria-label={`№ ${shortSerial(label.serial)}, ${STATE_WORD[label.state]}`}
                            data-state={label.state}
                            className={`relative grid place-items-center overflow-hidden rounded-sm text-st-small font-semibold tnum ${
                                numbered
                                    ? 'h-[clamp(26px,4.4vmin,48px)]'
                                    : 'h-[clamp(10px,1.8vmin,20px)]'
                            } ${
                                label.state === 'scanned'
                                    ? 'border-[1.5px] border-batch-ok text-ink'
                                    : label.state === 'refused'
                                      ? 'border-[1.5px] border-batch-bad text-on-batch-bad'
                                      : 'border-[1.5px] border-dashed border-line-strong bg-batch-slot text-ink-subtle'
                            } ${running && index === latest ? 'outline-2 outline-offset-2 outline-ink' : ''}`}
                        >
                            {filled && (
                                <span
                                    key={label.state}
                                    aria-hidden="true"
                                    className={`absolute inset-0 ${
                                        label.state === 'scanned'
                                            ? 'bg-batch-ok/50'
                                            : 'bg-batch-bad'
                                    } ${fresh ? 'batch-fill' : ''}`}
                                />
                            )}
                            {numbered && (
                                <span className="relative">{tileNumber(label.serial)}</span>
                            )}
                        </li>
                    );
                })}
            </ol>
        </section>
    );
}
