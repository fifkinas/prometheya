import { useId } from 'react';
import { AlertTriangle } from 'lucide-react';

import type { OrderRoute } from '@/api/orders.api';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';

import { refusalAnchor } from './refusal';
import { KINDS, lastStageWord, tickedCount, unscannedWords } from './stageWords';

/** The title of the box that cannot be unticked: one stage always stays. */
const LAST_TICK = 'Потрібен хоча б один етап';

/**
 * «Етапи зі сканером» of one order («ЗВ-5», P-183 S6, owner 06.12.2026) — one
 * block, used by «Нове замовлення» and «Виправити» alike (and by
 * «Продовжити» when «ЗВ-7» opens the same form).
 *
 * Five ticks in the line's order. What they decide lives on the server: what
 * a table requires of this order's packs, when a pack is ready, the bar and
 * the date. The block holds no copy of that rule; it only says, from the ticks
 * as they stand, after which stage a pack may ship, which work stages nobody
 * requires, and — in words and with the warning mark, never by colour alone —
 * that without «ВТК» the packs leave unchecked.
 *
 * The last remaining tick cannot be taken off (its box is disabled and says
 * why), so the form never sends an empty set; if the server refuses one
 * anyway its own sentence stands here (`where: {field: 'route'}`). No confirm
 * window: a tick is put back as easily as it is taken off.
 */
export default function ScanStages({
    route,
    onChange,
    error,
}: {
    route: OrderRoute;
    onChange: (route: OrderRoute) => void;
    /** The server's refusal of the ticks, drawn at the block. */
    error: string | undefined;
}) {
    const titleId = useId();
    const errorId = `${titleId}-refusal`;
    const last = lastStageWord(route);
    const skipped = unscannedWords(route);
    const alone = tickedCount(route) === 1;

    return (
        <section
            id={refusalAnchor('route')}
            aria-labelledby={titleId}
            className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-5"
        >
            <h3 id={titleId} className="m-0 text-base font-semibold text-ink">
                Етапи зі сканером
            </h3>
            <div
                role="group"
                aria-labelledby={titleId}
                // A group cannot be `aria-invalid`; the refusal is read with it instead.
                aria-describedby={error ? errorId : undefined}
                className="flex flex-wrap gap-x-5"
            >
                {KINDS.map((kind) => {
                    const locked = alone && route[kind];
                    return (
                        <label
                            key={kind}
                            title={locked ? LAST_TICK : undefined}
                            className={`flex min-h-[44px] items-center gap-2 text-base text-ink ${
                                locked ? 'cursor-not-allowed' : 'cursor-pointer'
                            }`}
                        >
                            <input
                                type="checkbox"
                                className="h-5 w-5 accent-accent"
                                checked={route[kind]}
                                disabled={locked}
                                title={locked ? LAST_TICK : undefined}
                                onChange={() => onChange({ ...route, [kind]: !route[kind] })}
                            />
                            {STATION_KIND_LABELS[kind]}
                        </label>
                    );
                })}
            </div>

            {last && (
                <p className="m-0 text-[13px] text-ink sm:text-xs">
                    Виріб готовий до відправки після етапу «{last}».
                </p>
            )}
            {skipped && (
                <p className="m-0 text-[13px] text-ink-muted sm:text-xs">
                    {`Без позначки: ${skipped}. Сканувати там можна, але це не обов'язково.`}
                </p>
            )}
            {!route.testing && (
                <p className="m-0 flex items-start gap-1.5 text-[13px] font-semibold text-ink sm:text-xs">
                    <AlertTriangle
                        aria-hidden="true"
                        className="mt-px h-4 w-4 shrink-0 text-warning"
                    />
                    <span>Без «ВТК» вироби поїдуть без перевірки.</span>
                </p>
            )}
            {error && (
                <p
                    id={errorId}
                    role="alert"
                    className="m-0 text-[13px] font-semibold text-danger sm:text-xs"
                >
                    {error}
                </p>
            )}
        </section>
    );
}
