import { useState } from 'react';

import type { OrderCheck } from '@/api/orders.api';
import { Button } from '@/components/ui';
import { formatStartDate } from '@/lib/date';

import OrderStockLines from '../OrderStockLines';
import { etaSentence, WORK_STAGE_WORDS } from '../etaWords';
import { OrderNo, OrderNos } from '../OrderNo';
import { PLANT_FIRST_LINE } from './entry';

/**
 * «Завод відповідає» («У-9a», P-167 D3 with amendments A and C): what the
 * plant says about the lines as typed, before the press — the shelf, the date
 * and the place in the queue. Every figure is the server's (`POST
 * /orders/check`); this block words them and recomputes nothing.
 */

export type PlantState =
    | { kind: 'idle' }
    | { kind: 'waiting' }
    | { kind: 'failed'; cause: string; retry: () => void }
    | { kind: 'answer'; check: OrderCheck };

/** «12.12» — the day and the month, as the form's sentences say a date. */
const day = (iso: string): string => formatStartDate(iso);

const WARNING_BOX =
    'm-0 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm font-semibold text-ink';
const DIVIDER = 'border-t border-line pt-4';

/** The quiet text button of amendment C: «Показати залишки». */
function TextButton({ children, onClick }: { children: string; onClick: () => void }) {
    return (
        <button
            type="button"
            onClick={onClick}
            className="self-start text-sm font-semibold text-accent-text underline underline-offset-4 hover:no-underline"
        >
            {children}
        </button>
    );
}

/** (a) The shelf: one sentence first; the table opens by itself only when something is short or unknown. */
function Shelf({ check }: { check: OrderCheck }) {
    const [shown, setShown] = useState<boolean | null>(null);
    const open = shown ?? check.status !== 'ok';
    const tone =
        check.status === 'ok'
            ? 'border-success/40 bg-success/10'
            : check.status === 'short'
              ? 'border-danger/40 bg-danger/10'
              : 'border-warning/40 bg-warning/10';
    return (
        <div className="flex flex-col gap-3">
            {/* `unknown` names every article without components in one sentence; a long code may break anywhere. */}
            <p
                id={PLANT_FIRST_LINE}
                className={`m-0 rounded-md border px-4 py-3 text-sm font-semibold text-ink [overflow-wrap:anywhere] ${tone}`}
            >
                {check.sentence}
            </p>
            {/* «Ж-10» E5: a card counted by its cells line alone — the form does
                not let «Складу вистачає» stand for what was never checked. */}
            {check.partial === true && (
                <p className="m-0 text-sm text-ink-muted">
                    Перевірено тільки елементи — решту складу виробу не внесено.
                </p>
            )}
            {check.lines.length > 0 && (
                <TextButton onClick={() => setShown(!open)}>
                    {open ? 'Сховати залишки' : 'Показати залишки'}
                </TextButton>
            )}
            {open && check.lines.length > 0 && (
                <OrderStockLines answer={check} withSentence={false} />
            )}
        </div>
    );
}

/** The one act of amendment A: the term written into «Термін», the check asked again. */
function SetTerm({ iso, onSetDue }: { iso: string; onSetDue: (iso: string) => void }) {
    return (
        <Button
            type="button"
            size="sm"
            variant="outline"
            className="self-start"
            onClick={() => onSetDue(iso)}
        >
            Поставити термін {day(iso)}
        </Button>
    );
}

/** The date in its plain form: the semibold sentence, the slowest stage muted under it. */
function PlainDate({ sentence, stage }: { sentence: string; stage: string }) {
    return (
        <p className="m-0 flex flex-col gap-1 text-sm">
            <span className="font-semibold text-ink">
                {sentence}
                <span className="sr-only"> · </span>
            </span>
            <span className="text-ink-muted">найповільніший етап — {stage}</span>
        </p>
    );
}

/** (b) The date, and (c) the queue — amendment A's four cases. */
function DateAndQueue({
    check,
    due,
    onSetDue,
}: {
    check: OrderCheck;
    due: string | null;
    onSetDue: (iso: string) => void;
}) {
    const eta = check.eta;
    const queue = check.queue;
    if (!eta) return null;
    if (eta.state !== 'estimate') {
        return (
            <div className={DIVIDER}>
                <p className="m-0 text-sm font-semibold text-ink">{etaSentence(eta)}</p>
            </div>
        );
    }
    const late = queue?.late ?? [];
    const plantLater = due !== null && eta.at > due;
    const clean = eta.clean_due ?? null;
    // When the plant cannot make the term, the act stands under the date;
    // when only another order is pushed late, it stands under those lines.
    const actAtDate = due === null || (clean !== null && (plantLater || late.length === 0));
    const actAtQueue = !actAtDate && clean !== null && late.length > 0;
    return (
        <>
            <div className={`${DIVIDER} flex flex-col gap-2`}>
                {due === null ? (
                    // No term is not a warning: the plain form of the clean case and the act.
                    <>
                        <PlainDate
                            sentence={`Без терміну замовлення стає в кінець черги: ≈ ${day(eta.at)}`}
                            stage={WORK_STAGE_WORDS[eta.bottleneck]}
                        />
                        <SetTerm iso={eta.at} onSetDue={onSetDue} />
                    </>
                ) : plantLater ? (
                    <>
                        <p role="status" className={WARNING_BOX}>
                            До {day(due)} завод не встигне.
                            {clean !== null && (
                                <>
                                    <br />
                                    Найближчий термін без запізнень — {day(clean)}.
                                </>
                            )}
                        </p>
                        {clean !== null && <SetTerm iso={clean} onSetDue={onSetDue} />}
                    </>
                ) : (
                    <>
                        <PlainDate
                            sentence={`Завод закінчить це замовлення ≈ ${day(eta.at)}`}
                            stage={WORK_STAGE_WORDS[eta.bottleneck]}
                        />
                        {actAtDate && clean !== null && (
                            <>
                                <p role="status" className={WARNING_BOX}>
                                    Найближчий термін без запізнень — {day(clean)}.
                                </p>
                                <SetTerm iso={clean} onSetDue={onSetDue} />
                            </>
                        )}
                    </>
                )}
            </div>
            {(eta.ahead.length > 0 || late.length > 0) && (
                <div className={`${DIVIDER} flex flex-col gap-2`}>
                    {eta.ahead.length > 0 && (
                        <p className="m-0 text-sm font-semibold text-ink">
                            Перед ним у черзі: <OrderNos ids={eta.ahead} />
                        </p>
                    )}
                    {late.length > 0 && due !== null && (
                        <div role="status" className={WARNING_BOX}>
                            {late.map((order) => (
                                <p key={order.id} className="m-0">
                                    З терміном {day(due)} замовлення <OrderNo id={order.id} /> буде
                                    готове ≈ {day(order.at)} — пізніше свого терміну{' '}
                                    {day(order.due_date)}.
                                </p>
                            ))}
                            {actAtQueue && clean !== null && (
                                <p className="m-0 mt-1">
                                    Найближчий термін без запізнень — {day(clean)}.
                                </p>
                            )}
                        </div>
                    )}
                    {actAtQueue && clean !== null && <SetTerm iso={clean} onSetDue={onSetDue} />}
                </div>
            )}
        </>
    );
}

export default function PlantAnswer({
    state,
    due,
    onSetDue,
}: {
    state: PlantState;
    due: string | null;
    onSetDue: (iso: string) => void;
}) {
    return (
        <section
            aria-labelledby="order-form-plant"
            className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-5"
        >
            <h3 id="order-form-plant" className="m-0 text-base font-semibold text-ink">
                Завод відповідає
            </h3>
            {state.kind === 'idle' && (
                <p id={PLANT_FIRST_LINE} className="m-0 text-sm text-ink-muted">
                    Додайте виріб і кількість — завод одразу відповість, чи вистачає складу і коли
                    буде готово.
                </p>
            )}
            {state.kind === 'waiting' && (
                // The owner's own word for the wait (02.10.2026, «У-2b»):
                // «вводит количество… ждёт… там снизу пишет „очікуйте“».
                <p
                    id={PLANT_FIRST_LINE}
                    role="status"
                    className="m-0 text-sm font-semibold text-ink"
                >
                    Очікуйте — рахуємо комплектуючі й перевіряємо склад…
                </p>
            )}
            {state.kind === 'failed' && (
                <div className="flex flex-col gap-2">
                    <p
                        id={PLANT_FIRST_LINE}
                        role="alert"
                        className="m-0 text-sm font-semibold text-danger"
                    >
                        {state.cause}
                    </p>
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="self-start"
                        onClick={state.retry}
                    >
                        Запитати ще раз
                    </Button>
                </div>
            )}
            {state.kind === 'answer' && (
                <>
                    <Shelf key={state.check.status} check={state.check} />
                    <DateAndQueue check={state.check} due={due} onSetDue={onSetDue} />
                </>
            )}
        </section>
    );
}
