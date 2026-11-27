import type { ReactNode } from 'react';

import type { LabelRunView } from '@/api/production.api';
import { Button } from '@/components/ui';
import {
    doneCount,
    LABEL_TONE,
    labelWord,
    lastLabels,
    needsPick,
    pickRows,
    remainingCount,
    RUN_CLOSED,
    RUN_DONE,
    RUN_PRINTING,
    RUN_STOPPED,
    runSubjectLine,
    stoppedTitle,
    uncertainLabels,
} from '@/features/production/labelRun';
import { serialForPeople } from '@/lib/serial';
import { StationButton } from './StationButton';
import type { LabelRunControl } from './useLabelRun';

type Variant = 'station' | 'phone';

/** The type of each variant: the wall's vmin scale, the phone's fixed sizes. */
const TYPE = {
    station: {
        body: 'text-st-body',
        header: 'text-st-header',
        title: 'text-st-title',
        big: 'text-st-serial',
        gap: 'gap-[1.5vmin]',
        pad: 'px-[2.5vmin] py-[2vmin]',
    },
    phone: {
        body: 'text-sm',
        header: 'text-lg',
        title: 'text-2xl',
        big: 'text-base',
        gap: 'gap-4',
        pad: 'p-5',
    },
} as const;

interface ActionProps {
    variant: Variant;
    tone: 'primary' | 'outline';
    onClick: () => void;
    disabled?: boolean;
    isLoading?: boolean;
    className?: string;
    pressed?: boolean;
    children: ReactNode;
}

/** One press on the card: the station's button on the wall, the app's on the phone. */
function Action({ variant, tone, pressed, className = '', ...rest }: ActionProps) {
    if (variant === 'station') {
        return (
            <StationButton
                tone={tone}
                aria-pressed={pressed}
                className={className}
                {...rest}
            />
        );
    }
    return (
        <Button
            variant={tone === 'primary' ? 'primary' : 'secondary'}
            size="lg"
            aria-pressed={pressed}
            className={`w-full ${className}`}
            {...rest}
        />
    );
}

interface LabelRunCardProps {
    control: LabelRunControl & { run: LabelRunView };
    variant: Variant;
}

/**
 * The run card («ДР-2», P-166 D3/D6): a unit run label by label.
 *
 * A «Друкується» — the counter, the bar, the label in hand, «Зупинити друк»
 * and the last five labels. B «Зупинився» — the cause, one question about
 * the one label that may have paper (or, on a printer that cannot be asked,
 * B2's pick of the last whole label), then «Продовжити друк: ще N» on the
 * SAME run and «Не друкувати решту (N)». C — what came of it. The station and
 * the phone draw the same card; only the type and the buttons differ.
 *
 * The person's answer is held here until a press carries it: the counter
 * already says what it will make of the run, and the sentence says it will
 * be counted rather than that it was — nothing is written until the press.
 */
export default function LabelRunCard({ control, variant }: LabelRunCardProps) {
    const { run, answer, pending } = control;
    const t = TYPE[variant];
    const station = variant === 'station';
    const done = doneCount(run, answer);
    const left = Math.max(run.requested - done, 0);
    const share = run.requested > 0 ? Math.min(done / run.requested, 1) : 0;
    const subject = runSubjectLine(run);
    const counter = `${done} із ${run.requested}`;
    const busy = pending !== null;

    const head = station ? (
        <div className="flex flex-wrap items-baseline justify-between gap-x-[3vmin]">
            <span className="overline">Друк наклейок</span>
            <span className={`${t.body} text-ink-muted`}>{run.printer_label}</span>
        </div>
    ) : (
        <span className="overline">{`Друк наклейок · ${run.printer_label}`}</span>
    );

    const bar = (
        <div
            role="progressbar"
            aria-label="Надруковано наклейок"
            aria-valuemin={0}
            aria-valuemax={run.requested}
            aria-valuenow={done}
            className={`${station ? 'h-[1.6vmin] min-h-2' : 'h-2'} w-full shrink-0 overflow-hidden rounded-full bg-surface-hover`}
        >
            <div className="h-full bg-st-accent" style={{ width: `${share * 100}%` }} />
        </div>
    );

    // The big counter on the wall; one line on the phone, under the title.
    const bigCounter = (trailing?: ReactNode) =>
        station ? (
            <div className="flex flex-wrap items-end justify-between gap-[2vmin]">
                <div className="flex items-baseline gap-[2vmin]">
                    <span className={`${t.big} font-bold tnum text-ink`}>
                        {done}
                        <span className={`${t.title} text-ink-muted`}> із </span>
                        {run.requested}
                    </span>
                    <span className={`${t.body} text-ink-muted`}>{`залишилось ${left}`}</span>
                </div>
                {trailing}
            </div>
        ) : (
            <p className={`${t.body} tnum text-ink-muted`}>
                {`${counter} · залишилось ${left}`}
            </p>
        );

    const readFailed = control.readError && (
        <p role="status" className={`${t.body} text-warning`}>
            {`Стан друку не оновився, показано останній: ${control.readError}`}
        </p>
    );
    const refused = control.error && (
        <p role="alert" className={`${t.body} font-semibold text-danger`}>
            {control.error}
        </p>
    );

    let body: ReactNode;
    if (run.state === RUN_PRINTING) {
        const stopButton = (
            <div className={`flex flex-col ${station ? 'items-end gap-[0.5vmin]' : 'gap-1'}`}>
                <Action
                    variant={variant}
                    tone="outline"
                    isLoading={pending === 'stop'}
                    disabled={busy}
                    onClick={control.stop}
                >
                    Зупинити друк
                </Action>
                <span className={`${station ? 'text-st-body' : 'text-sm'} text-ink-muted`}>
                    {station
                        ? 'зупиниться після наклейки в принтері'
                        : 'Зупиниться після наклейки в принтері.'}
                </span>
            </div>
        );
        body = (
            <>
                <h2 className={`${t.title} font-bold text-ink`}>Друкується</h2>
                {bigCounter(station ? stopButton : undefined)}
                {bar}
                {!station && stopButton}
                {run.in_hand && (
                    <p className={`${t.header} font-semibold tnum text-ink`}>
                        {`Зараз друкується ${serialForPeople(run.in_hand)}`}
                    </p>
                )}
                <LastLabels run={run} variant={variant} />
            </>
        );
    } else if (run.state === RUN_STOPPED) {
        body = <Stopped control={control} variant={variant} bigCounter={bigCounter} bar={bar} />;
    } else {
        // C: what came of it. A closed run says what was not printed and that
        // those numbers are gone; a label nobody answered for stays.
        const silent = run.confirm_mode === null;
        const title =
            run.state === RUN_DONE
                ? silent
                    ? `Надіслано на принтер ${counter}`
                    : `Надруковано ${counter}`
                : `Друк закрито: надруковано ${run.printed} із ${run.requested}`;
        const unanswered = run.state === RUN_CLOSED ? uncertainLabels(run).at(-1) : undefined;
        body = (
            <>
                <h2 className={`${t.title} font-bold text-ink`}>{title}</h2>
                {bar}
                {run.state === RUN_CLOSED && run.dropped > 0 && (
                    <p className={`${t.body} text-ink`}>
                        {`Не надруковано ${run.dropped} — ці номери видалено.`}
                    </p>
                )}
                {unanswered && (
                    <p className={`${t.body} text-warning`}>
                        {`Невідомо, чи вийшла наклейка ${serialForPeople(unanswered.serial)}, — номер залишено.`}
                    </p>
                )}
                {run.confirm_mode !== 'printer' && (
                    <p className={`${t.body} text-ink-muted`}>
                        Цей принтер не повідомляє про папір — перелічіть наклейки на столі.
                    </p>
                )}
            </>
        );
    }

    return (
        <section
            aria-label="Друк наклейок"
            className={`flex min-h-0 flex-col ${t.gap} ${t.pad} rounded-lg border border-line bg-surface ${station ? 'h-full' : ''}`}
        >
            {head}
            {subject && (
                <p className={`${t.body} text-ink-muted`}>
                    {run.order_id !== null && run.battery_name ? (
                        <>
                            {`Замовлення № ${run.order_id} · `}
                            <span className="font-semibold text-ink">{run.battery_name}</span>
                        </>
                    ) : (
                        <span className="font-semibold text-ink">{subject}</span>
                    )}
                </p>
            )}
            {body}
            {readFailed}
            {refused}
        </section>
    );
}

function LastLabels({ run, variant }: { run: LabelRunView; variant: Variant }) {
    const station = variant === 'station';
    const rows = lastLabels(run);
    if (rows.length === 0) return null;
    return (
        <div className={`flex min-h-0 flex-col ${station ? 'gap-[0.5vmin]' : 'gap-1'}`}>
            <span className="overline">Останні наклейки</span>
            <ul className="flex flex-col divide-y divide-line">
                {rows.map((label) => {
                    const word = labelWord(label, run.confirm_mode);
                    const inHand = label.state === 'sent' && run.confirm_mode !== null;
                    return (
                        <li
                            key={label.serial}
                            className={`flex items-center justify-between gap-4 ${station ? 'px-[1vmin] py-[0.6vmin]' : 'py-2'} ${inHand ? 'border-l-4 border-st-accent bg-surface-hover' : ''}`}
                        >
                            <span
                                className={`${station ? 'text-st-header' : 'text-base'} font-semibold tnum text-ink`}
                            >
                                {serialForPeople(label.serial)}
                            </span>
                            <span
                                className={`${station ? 'text-st-body' : 'text-sm'} ${LABEL_TONE[word.tone]}`}
                            >
                                {word.text}
                            </span>
                        </li>
                    );
                })}
            </ul>
        </div>
    );
}

interface StoppedProps {
    control: LabelRunControl & { run: LabelRunView };
    variant: Variant;
    bigCounter: () => ReactNode;
    bar: ReactNode;
}

/** B and B2: the cause, the one question, then «Продовжити друк» / «Не друкувати решту». */
function Stopped({ control, variant, bigCounter, bar }: StoppedProps) {
    const { run, answer, pending } = control;
    const t = TYPE[variant];
    const station = variant === 'station';
    const busy = pending !== null;
    const remaining = remainingCount(run, answer);
    const pick = run.uncertain !== null && needsPick(run);
    // B2 holds both presses until a label is picked, as its picture does; B
    // lets «Продовжити» go and the server asks for the answer in its words.
    const held = pick && answer === null;
    const uncertain = run.uncertain ? serialForPeople(run.uncertain) : null;
    const box = `flex flex-col ${station ? 'gap-[1vmin] px-[2vmin] py-[1.5vmin]' : 'gap-3 p-4'} rounded-lg border-2 border-line-strong`;

    let question: ReactNode = null;
    if (run.uncertain !== null && uncertain) {
        if (answer !== null && !pick) {
            question = (
                <div
                    role="status"
                    className={`${box} ${answer ? 'border-success/40' : 'border-warning/40'}`}
                >
                    <p className={`${t.header} font-semibold ${answer ? 'text-success' : 'text-warning'}`}>
                        {answer
                            ? `Наклейка ${uncertain} ціла — її буде зараховано.`
                            : `Наклейка ${uncertain} не вийшла — її не буде зараховано.`}
                    </p>
                    <button
                        type="button"
                        className={`self-start ${t.body} text-ink-muted underline underline-offset-4`}
                        onClick={() => control.setAnswer(null)}
                    >
                        Змінити відповідь
                    </button>
                </div>
            );
        } else if (pick) {
            question = (
                <div className={box}>
                    <p className={`${t.header} font-semibold text-ink`}>
                        Яка наклейка вийшла останньою цілою? Відскануйте її або виберіть у
                        списку.
                    </p>
                    <ul className="flex flex-col divide-y divide-line">
                        {pickRows(run).map(({ label, answer: means }) => {
                            const word = labelWord(label, run.confirm_mode);
                            const picked = means !== null && means === answer;
                            const row = (
                                <>
                                    <span
                                        className={`${station ? 'text-st-header' : 'text-base'} font-semibold tnum text-ink`}
                                    >
                                        {serialForPeople(label.serial)}
                                    </span>
                                    <span className={`${t.body} ${LABEL_TONE[word.tone]}`}>
                                        {picked ? 'остання ціла' : word.text}
                                    </span>
                                </>
                            );
                            const rowClass = `flex w-full items-center justify-between gap-4 ${station ? 'min-h-st-action px-[1vmin]' : 'min-h-12 px-2'}`;
                            return (
                                <li key={label.serial}>
                                    {means === null ? (
                                        <div className={rowClass}>{row}</div>
                                    ) : (
                                        <button
                                            type="button"
                                            aria-pressed={picked}
                                            className={`${rowClass} rounded-md text-left hover:bg-surface-hover aria-pressed:bg-st-accent/15`}
                                            onClick={() => control.setAnswer(means)}
                                        >
                                            {row}
                                        </button>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                </div>
            );
        } else {
            question = (
                <div className={box}>
                    <p className={`${t.header} font-semibold text-ink`}>
                        {`Наклейка ${uncertain} вийшла цілою?`}
                    </p>
                    <div className={`flex ${station ? 'gap-[1.5vmin]' : 'gap-3'}`}>
                        <Action
                            variant={variant}
                            tone="outline"
                            disabled={busy}
                            onClick={() => control.setAnswer(true)}
                        >
                            Так, ціла
                        </Action>
                        <Action
                            variant={variant}
                            tone="outline"
                            disabled={busy}
                            onClick={() => control.setAnswer(false)}
                        >
                            Ні
                        </Action>
                    </div>
                    {station && (
                        <p className={`${t.body} text-ink-muted`}>
                            Можна відсканувати цю наклейку — це теж відповідь «Так, ціла».
                        </p>
                    )}
                </div>
            );
        }
    }

    return (
        <>
            <h2 className={`${t.title} font-bold text-warning`}>{stoppedTitle(run)}</h2>
            {run.stop_detail && <p className={`${t.body} text-ink`}>{run.stop_detail}</p>}
            {!pick && bigCounter()}
            {!pick && bar}
            <div className={`flex min-h-0 flex-col ${t.gap} ${station ? 'overflow-y-auto' : ''}`}>
                {question}
            </div>
            {held && (
                <p className={`${t.body} text-ink-muted`}>
                    Спершу виберіть останню цілу наклейку або відскануйте її.
                </p>
            )}
            <div
                className={`flex ${station ? 'mt-auto gap-[1.5vmin] [&>*]:flex-1' : 'flex-col gap-3'}`}
            >
                <Action
                    variant={variant}
                    tone="primary"
                    disabled={held || (busy && pending !== 'resume')}
                    isLoading={pending === 'resume'}
                    onClick={control.resume}
                >
                    {held
                        ? 'Продовжити друк'
                        : remaining > 0
                          ? `Продовжити друк: ще ${remaining}`
                          : 'Завершити запуск'}
                </Action>
                {(held || remaining > 0) && (
                    <Action
                        variant={variant}
                        tone="outline"
                        disabled={held || (busy && pending !== 'close')}
                        isLoading={pending === 'close'}
                        onClick={control.close}
                    >
                        {held ? 'Не друкувати решту' : `Не друкувати решту (${remaining})`}
                    </Action>
                )}
            </div>
        </>
    );
}
