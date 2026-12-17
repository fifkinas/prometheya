import { useQuery } from '@tanstack/react-query';
import { useState, type KeyboardEvent } from 'react';

import { productionApi, type MyTableDefectBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { padSerial, serialForPeople } from '@/lib/serial';

import { FLOOR_DEFECT_DEFAULT, reasonsAt } from '../floorDefect';
import type { WedgeScanner } from '../useWedgeScanner';
import { DeskButton } from './DeskButton';
import { defectWords } from './deskText';

interface DeskDefectProps {
    /** The number in the form, as a person reads it («2808»); '' when none yet. */
    serial: string;
    setSerial: (serial: string) => void;
    /** The table's last scan, offered back after «Інший номер». */
    lastSerial: string | null;
    isPending: boolean;
    error: string | null;
    onSubmit: (body: MyTableDefectBody) => void;
    onCancel: () => void;
    fieldKeyDown?: WedgeScanner['fieldKeyDown'] | undefined;
}

/**
 * «Р-27w-1» (P-217 W6, pictures 06 and 06b): «Брак» as a pane of the desk,
 * not a window. It opens on the table's last scan; a scan while it is open
 * takes its place. «Інший номер» empties it and asks for a scan, with the
 * last scan one press away and a field for a label that does not read.
 *
 * The reason is a choice of the director's list; the red button says what
 * will be written, «Записати брак: Пошкоджений корпус», so the press is
 * read before it is made. The assembly table has one stage, so it is a line,
 * not a choice. The body goes out exactly as the dialog builds it («З-12»).
 */
export default function DeskDefect({
    serial,
    setSerial,
    lastSerial,
    isPending,
    error,
    onSubmit,
    onCancel,
    fieldKeyDown,
}: DeskDefectProps) {
    const [reason, setReason] = useState<string | null>(null);
    const [typing, setTyping] = useState(false);
    const stage = FLOOR_DEFECT_DEFAULT.assembly;
    const options = useQuery({
        queryKey: productionKeys.defectReasons(),
        queryFn: () => productionApi.getDefectReasons(),
        staleTime: 5 * 60_000,
    });
    const reasons = reasonsAt('assembly', options.data?.reasons ?? []);
    const trimmed = serial.trim();
    const lostDigits = trimmed.startsWith('0') && trimmed.length !== 10;
    const shown = trimmed === '' ? null : serialForPeople(padSerial(trimmed) ?? trimmed);

    const submit = () => {
        if (trimmed === '') return;
        onSubmit({
            serial: lostDigits ? trimmed : (padSerial(trimmed) ?? trimmed),
            defect_stage: stage,
            ...(reason === null ? {} : { defect_reason: reason }),
        });
    };

    const head = (
        <div className="flex h-dk-target shrink-0 items-center">
            <h2 className="text-dk-title font-bold text-ink">Брак</h2>
        </div>
    );

    if (typing || trimmed === '') {
        return (
            <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
                {head}
                {typing ? (
                    <div className="flex min-h-0 flex-1 flex-col gap-[1.33vmin]">
                        <label htmlFor="desk-defect-serial" className="text-dk-body text-ink-muted">
                            Номер етикетки
                        </label>
                        <input
                            id="desk-defect-serial"
                            // The field the person asked for by «Ввести номер»: focusing
                            // it is the press itself, not a surprise.
                            autoFocus
                            inputMode="numeric"
                            autoComplete="off"
                            value={serial}
                            onChange={(e) => setSerial(e.target.value.slice(0, 32))}
                            onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
                                if (e.key === 'Enter' && serial.trim() !== '') {
                                    e.preventDefault();
                                    setTyping(false);
                                    return;
                                }
                                fieldKeyDown?.(e, setSerial);
                            }}
                            className="min-h-dk-action w-full max-w-[60vmin] rounded-xl border-2 border-line-strong bg-surface px-[2vmin] text-dk-title font-bold tnum text-ink outline-none focus:border-accent"
                        />
                    </div>
                ) : (
                    <div className="flex min-h-0 flex-1 flex-col justify-center gap-[1.66vmin]">
                        <p className="text-dk-figure font-bold text-ink">
                            Відскануйте етикетку бракованого виробу
                        </p>
                        <p className="text-dk-label text-ink-muted">
                            Етикетка не читається - введіть номер.
                        </p>
                    </div>
                )}
                {error && (
                    <p role="alert" className="shrink-0 text-dk-body font-semibold text-danger">
                        {error}
                    </p>
                )}
                <div className="flex shrink-0 items-stretch gap-[1.66vmin]">
                    <DeskButton onClick={onCancel}>Скасувати</DeskButton>
                    <span className="flex-1" />
                    {typing ? (
                        <DeskButton
                            disabled={serial.trim() === ''}
                            onClick={() => setTyping(false)}
                        >
                            Далі
                        </DeskButton>
                    ) : (
                        <>
                            {lastSerial && (
                                <DeskButton onClick={() => setSerial(lastSerial)}>
                                    {`Останній скан ${serialForPeople(padSerial(lastSerial) ?? lastSerial)}`}
                                </DeskButton>
                            )}
                            <DeskButton onClick={() => setTyping(true)}>Ввести номер</DeskButton>
                        </>
                    )}
                </div>
            </div>
        );
    }

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.33vmin]">
            {head}
            <div className="flex shrink-0 items-end justify-between gap-[3vmin]">
                <div className="flex min-w-0 flex-col">
                    <span className="text-dk-body text-ink-muted">Відскановано</span>
                    <span className="truncate text-dk-figure font-bold tnum text-ink">{shown}</span>
                </div>
                <DeskButton size="small" onClick={() => setSerial('')}>
                    Інший номер
                </DeskButton>
            </div>
            <div className="flex shrink-0 flex-wrap items-baseline justify-between gap-x-[3vmin]">
                <span className="text-dk-head font-semibold text-ink">Причина</span>
                <span className="text-dk-body text-ink-muted">{`Зіпсовано на етапі: ${stage}`}</span>
            </div>
            <div className="grid min-h-0 flex-1 auto-rows-[minmax(var(--spacing-dk-target),clamp(56px,12.6vmin,120px))] grid-cols-2 content-start gap-[1.33vmin] overflow-hidden">
                {options.isError && (
                    <p className="col-span-2 text-dk-body text-ink-muted">
                        Причини не завантажились. Брак можна записати без причини.
                    </p>
                )}
                {reasons.map((r) => {
                    const on = reason === r.code;
                    return (
                        <button
                            key={r.id}
                            type="button"
                            aria-pressed={on}
                            onClick={() => setReason(on ? null : r.code)}
                            className={`flex items-center rounded-xl px-[2.66vmin] text-left text-dk-head font-semibold ${
                                on
                                    ? 'bg-ink text-canvas'
                                    : 'bg-surface-raised text-ink hover:bg-surface-hover'
                            }`}
                        >
                            <span className="line-clamp-2 [overflow-wrap:anywhere]">{r.code}</span>
                        </button>
                    );
                })}
            </div>
            {error && (
                <p role="alert" className="shrink-0 text-dk-body font-semibold text-danger">
                    {error}
                </p>
            )}
            <div className="flex shrink-0 items-stretch gap-[1.66vmin]">
                <DeskButton onClick={onCancel}>Скасувати</DeskButton>
                <DeskButton tone="bad" isLoading={isPending} onClick={submit}>
                    <span className="truncate">{defectWords(reason)}</span>
                </DeskButton>
            </div>
        </div>
    );
}
