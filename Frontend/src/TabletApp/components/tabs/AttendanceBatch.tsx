import { useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

import { Button, Input, Modal } from '@/components/ui';

import { peopleWord } from './attendanceDay';

/** What the popup can set on everybody selected, in the order it draws them. */
export type BatchChoice =
    | { kind: 'present'; hours: number; minutes: number }
    | { kind: 'clear' }
    | { kind: 'absent'; reason: 'vacation' | 'sick' | 'personal' | 'truancy' };

/** `refused` is the server's own words for the first refusal, or null. */
export interface BatchOutcome {
    refused: string | null;
}

type OptionId = 'present' | 'clear' | 'vacation' | 'sick' | 'personal' | 'truancy';

const OPTIONS: { id: OptionId; label: string; tone: string }[] = [
    { id: 'present', label: 'Присутні', tone: 'text-success' },
    { id: 'clear', label: 'Без відмітки', tone: 'text-warning' },
    { id: 'vacation', label: 'Відпустка', tone: 'text-info' },
    { id: 'sick', label: 'Лікарняний', tone: 'text-info' },
    { id: 'personal', label: 'Відгул', tone: 'text-ink' },
    { id: 'truancy', label: 'Прогул', tone: 'text-danger' },
];

const MINUTES = [
    { value: 0, label: '00' },
    { value: 15, label: '15' },
    { value: 30, label: '30' },
    { value: 45, label: '45' },
];

interface SelectionBarProps {
    count: number;
    onClear: () => void;
    onOpen: () => void;
}

/**
 * The bar that appears once somebody is ticked («Р-27» pass 2, S4).
 *
 * Glass, because the roster scrolls under it; it stands above the sticky
 * «Зберегти зміну» bar rather than replacing it, since a selection is not a
 * save and must not be mistaken for one.
 *
 * Portalled to `body`: the tab it belongs to entered with `animate-fade-in`
 * (dropped by «Р-27i» i-3), whose kept `transform` made that tab the
 * containing block of anything `fixed` inside it — the bar was pinned to the
 * foot of the whole list, a screen or more below the rows that raised it. The
 * portal stays: the panel's own entry rides a transform for 220 ms too.
 */
export function SelectionBar({ count, onClear, onOpen }: SelectionBarProps) {
    return createPortal(
        <div
            role="region"
            aria-label="Вибрані люди"
            data-selbar
            className="fixed inset-x-3 bottom-[calc(var(--dock-h,0px)+5.25rem+env(safe-area-inset-bottom))] z-30 mx-auto flex max-w-[1176px] flex-wrap items-center gap-3 rounded-lg border border-glass-line bg-glass py-2.5 pr-3 pl-4 shadow-3 backdrop-blur-[14px] backdrop-saturate-[1.15] md:bottom-24"
        >
            <span className="text-[15px] text-ink tabular-nums">
                <b className="text-lg font-extrabold">{count}</b> вибрано
                <span className="text-ink-muted"> · ще не збережено</span>
            </span>
            <span className="flex-1" />
            <Button variant="ghost" size="md" className="min-h-11" onClick={onClear}>
                Зняти вибір
            </Button>
            <Button size="md" className="min-h-11" onClick={onOpen}>
                {`Змінити явку ${peopleWord(count)}`}
            </Button>
        </div>,
        document.body,
    );
}

interface BatchPopupProps {
    names: string[];
    onClose: () => void;
    /** Resolves once every write has an answer; the popup closes only on none refused. */
    onApply: (choice: BatchChoice) => Promise<BatchOutcome>;
}

/**
 * «Явка для N людей» — one state and, for «Присутні», one set of hours for
 * everybody selected.
 *
 * The popup closes only when no write was refused (invariant 29): a refusal
 * is said here, in the server's words, and the selection stays so the
 * foreman can see whom it was about. A locked mark is skipped by the hook and
 * the note under the options says so before anything is pressed.
 */
export function BatchPopup({ names, onClose, onApply }: BatchPopupProps) {
    const [option, setOption] = useState<OptionId>('present');
    const [hours, setHours] = useState('9');
    const [minutes, setMinutes] = useState(0);
    const [pending, setPending] = useState(false);
    const [refused, setRefused] = useState<string | null>(null);

    const count = names.length;
    const shown = names.slice(0, 6).join(', ');
    const rest = count > 6 ? ` і ще ${count - 6}` : '';
    const hoursValue = Number.parseInt(hours, 10);
    const hoursValid = option !== 'present' || (Number.isFinite(hoursValue) && hoursValue <= 24);

    const apply = async () => {
        const choice: BatchChoice =
            option === 'present'
                ? { kind: 'present', hours: hoursValue, minutes }
                : option === 'clear'
                  ? { kind: 'clear' }
                  : { kind: 'absent', reason: option };
        setPending(true);
        setRefused(null);
        const outcome = await onApply(choice);
        setPending(false);
        if (outcome.refused) setRefused(outcome.refused);
        else onClose();
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            placement="bottom"
            chrome={false}
            ariaLabel={`Явка для ${peopleWord(count)}`}
            className="flex max-w-[440px] flex-col gap-3 rounded-lg border border-glass-line bg-glass px-[18px] pt-4 pb-[18px] text-ink shadow-3 backdrop-blur-[14px] backdrop-saturate-[1.15]"
        >
            <div className="flex items-center gap-2">
                <h2 className="m-0 text-lg font-bold">{`Явка для ${peopleWord(count)}`}</h2>
                <Button
                    variant="ghost"
                    size="icon"
                    className="ml-auto"
                    aria-label="Закрити"
                    onClick={onClose}
                >
                    <X size={18} aria-hidden="true" />
                </Button>
            </div>
            <p className="m-0 text-sm text-ink-muted">
                {shown}
                {rest}
            </p>
            <div
                role="radiogroup"
                aria-label="Стан на сьогодні"
                className="grid grid-cols-3 gap-1.5"
            >
                {OPTIONS.map(({ id, label, tone }) => {
                    const on = id === option;
                    return (
                        <button
                            key={id}
                            type="button"
                            role="radio"
                            aria-checked={on}
                            onClick={() => setOption(id)}
                            className={`min-h-12 rounded-md border-[1.5px] px-1 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${tone} ${
                                on ? 'border-accent bg-accent/10' : 'border-line-strong'
                            }`}
                        >
                            {label}
                        </button>
                    );
                })}
            </div>
            {option === 'present' && (
                <div className="flex items-center justify-between gap-3 pt-1">
                    <span className="text-sm font-semibold text-ink-muted">Години кожному</span>
                    <span className="flex items-center gap-1.5 text-sm text-ink-muted">
                        <span className="w-14">
                            <Input
                                inputSize="sm"
                                aria-label="Годин кожному"
                                inputMode="numeric"
                                pattern="[0-9]*"
                                value={hours}
                                onChange={(e) => setHours(e.target.value.replace(/\D/g, ''))}
                                className="tnum h-11 px-2 text-center"
                            />
                        </span>
                        год
                        {/* The second box, drawn as the rows draw theirs. */}
                        <span className="w-14">
                            <select
                                aria-label="Хвилин кожному"
                                value={minutes}
                                onChange={(e) => setMinutes(Number.parseInt(e.target.value, 10))}
                                className="tnum h-11 w-full cursor-pointer appearance-none rounded-md border border-line bg-surface-raised px-2 text-center text-sm text-ink [text-align-last:center] focus-visible:border-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                            >
                                {MINUTES.map((o) => (
                                    <option key={o.value} value={o.value}>
                                        {o.label}
                                    </option>
                                ))}
                            </select>
                        </span>
                        хв
                    </span>
                </div>
            )}
            <p className="m-0 text-[13px] text-ink-subtle">
                Явку, яку закріпило керівництво, це не змінить.
            </p>
            {refused && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {refused}
                </p>
            )}
            <div className="flex gap-2.5 pt-1">
                <Button variant="secondary" className="min-h-11 flex-1" onClick={onClose}>
                    Скасувати
                </Button>
                <Button
                    className="min-h-11 flex-[2]"
                    disabled={!hoursValid}
                    isLoading={pending}
                    onClick={() => void apply()}
                >
                    {`Застосувати до ${peopleWord(count)}`}
                </Button>
            </div>
        </Modal>
    );
}
