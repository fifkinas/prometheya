import type { StationBatch } from '@/api/production.api';
import type { BatteryColor } from '@/lib/batteryColor';
import { shortSerial, SERIAL_RE } from '@/lib/serial';

import { count } from '../runSubject';
import { useBoxHeight, vminPx } from './deskLayout';

interface DeskAfterPrintProps {
    batch: StationBatch;
    /** The run just printed, when this screen followed it: what was asked and what came out. */
    asked: { requested: number; printed: number } | null;
    article: string | null;
    color: BatteryColor | null;
    orderLine: string | null;
}

function tileNumber(serial: string): string {
    return SERIAL_RE.test(serial) && /[1-9]/.test(serial) ? shortSerial(serial) : serial;
}

/**
 * «Р-27w-1» (P-217 W5, picture 05): the table's last batch while it has
 * labels nobody scanned. What came out, the article and its order, and the
 * labels still to scan as tiles: as many as the box holds, the rest
 * counted. The bottom row is the frame's:
 * «До замовлень», «Вийшли не всі», «Друкувати ще».
 */
export default function DeskAfterPrint({
    batch,
    asked,
    article,
    color,
    orderLine,
}: DeskAfterPrintProps) {
    const [boxRef, height] = useBoxHeight();
    const waiting = batch.labels.filter((label) => label.state === 'waiting');
    const tile = vminPx(8, 48, 80);
    const gap = vminPx(1.33, 6, 12);
    const columns = 5;
    const rowsFit = height === null ? null : Math.max(1, Math.floor((height + gap) / (tile + gap)));
    const room = rowsFit === null ? waiting.length : rowsFit * columns;
    const shown = waiting.length > room ? waiting.slice(0, Math.max(0, room - 1)) : waiting;
    const hidden = waiting.length - shown.length;

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.33vmin]">
            <h2 className="shrink-0 text-dk-figure font-bold tnum text-ink">
                {asked
                    ? `Надруковано ${count(asked.printed)} із ${count(asked.requested)}`
                    : `Надруковано ${count(batch.printed)}`}
            </h2>
            {article && (
                <div
                    data-tint=""
                    className={`flex h-[clamp(52px,9.3vmin,96px)] shrink-0 items-center overflow-hidden rounded-xl px-[3.33vmin] ${
                        color ? '' : 'bg-surface-raised text-ink'
                    }`}
                    style={color ? { backgroundColor: color.bg, color: color.fg } : undefined}
                >
                    <p className="min-w-0 truncate text-dk-row font-bold" title={article}>
                        {article}
                    </p>
                </div>
            )}
            {orderLine && <p className="shrink-0 text-dk-body text-ink-muted">{orderLine}</p>}
            <div className="flex shrink-0 flex-wrap items-baseline justify-between gap-x-[3vmin]">
                <p className="text-dk-head text-ink">Відскануйте етикетку, коли виріб зібрано</p>
                <p className="text-dk-body tnum text-ink-muted">
                    {`${count(batch.scanned)} з ${count(batch.printed)}`}
                </p>
            </div>
            <div ref={boxRef} className="min-h-0 flex-1 overflow-hidden">
                <ul
                    aria-label="Етикетки, які ще не відскановано"
                    className="grid grid-cols-5"
                    style={{ gap: `${gap}px` }}
                >
                    {shown.map((label) => (
                        <li
                            key={label.serial}
                            style={{ height: `${tile}px` }}
                            className="flex items-center justify-center rounded-lg border border-line text-dk-row tnum text-ink-muted"
                        >
                            {tileNumber(label.serial)}
                        </li>
                    ))}
                    {hidden > 0 && (
                        <li
                            style={{ height: `${tile}px` }}
                            className="flex items-center justify-center rounded-lg text-dk-body tnum text-ink-muted"
                        >
                            {`ще ${count(hidden)}`}
                        </li>
                    )}
                </ul>
            </div>
        </div>
    );
}
