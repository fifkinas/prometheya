import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Paperclip } from 'lucide-react';

import { ordersApi } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import type { RegisterTruck } from '@/api/shipments.api';
import { Button, Input, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { plural } from '@/lib/plural';

import { kyivClock, kyivDate } from '../../production/kyivClock';
import { ArticleName } from '../ArticleName';
import { OrderNo } from '../OrderNo';
import { pieces } from '../words';
import { historyLines, linesTotal, truckLines } from './registerWords';
import { TRUCK_COLUMNS } from './truckColumns';
import { prepareWaybillFile, STATE_WORDS, type WaybillFile } from './waybillFiles';

/** The server's ceiling on a truck's live waybill scans (`TRUCK_FILES_MAX`). */
const TRUCK_FILES_MAX = 3;
const TOO_MANY = 'До однієї відправки можна додати не більше трьох файлів ТТН';

const STATE_TONES: Record<WaybillFile['state'], string> = {
    ready: 'text-success',
    refused: 'text-danger',
    sending: 'text-ink-muted',
    saved: 'text-success',
};

/**
 * «Додати ТТН» in place («ЗВ-16», P-215): the number, the files, or both, in
 * one form with one «Зберегти». Each file is its own line with its state, and
 * is sent on its own, so one refused file never hides the others; the form
 * closes only when everything it was given is on the server (invariant 29),
 * otherwise it stays with each line saying what happened to it.
 */
function WaybillAdd({ truck, onDone }: { truck: RegisterTruck; onDone: () => void }) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const picker = useRef<HTMLInputElement>(null);
    const [number, setNumber] = useState('');
    const [numberSaved, setNumberSaved] = useState(false);
    const [numberError, setNumberError] = useState<string | null>(null);
    const [files, setFiles] = useState<WaybillFile[]>([]);
    const [empty, setEmpty] = useState(false);
    const [saving, setSaving] = useState(false);
    const counter = useRef(0);

    const place = (key: string, next: Partial<WaybillFile>) =>
        setFiles((all) => all.map((one) => (one.key === key ? { ...one, ...next } : one)));

    const pick = async (picked: FileList | null) => {
        const chosen = picked ? Array.from(picked) : [];
        if (picker.current) picker.current.value = '';
        if (chosen.length === 0) return;
        setEmpty(false);
        const lines = await Promise.all(
            chosen.map((file) => prepareWaybillFile(file, `f${(counter.current += 1)}`)),
        );
        setFiles((all) => {
            // The three a truck holds count what is already on it.
            let room =
                TRUCK_FILES_MAX - truck.scans - all.filter((one) => one.state !== 'refused').length;
            return [
                ...all,
                ...lines.map((line) => {
                    if (line.state !== 'ready') return line;
                    if (room <= 0) return { ...line, state: 'refused' as const, reason: TOO_MANY };
                    room -= 1;
                    return line;
                }),
            ];
        });
    };

    const saveNumber = useMutation({
        mutationFn: () => ordersApi.setWaybill(truck.order.id, truck.id, number.trim()),
    });
    const attach = useMutation({
        mutationFn: (file: File) => ordersApi.attachWaybill(truck.order.id, truck.id, file),
    });

    const save = async () => {
        const typed = number.trim() !== '' && !numberSaved;
        const waiting = files.filter((one) => one.state === 'ready');
        if (!typed && waiting.length === 0) {
            setEmpty(true);
            return;
        }
        setSaving(true);
        let failed = false;
        if (typed) {
            setNumberError(null);
            try {
                const detail = await saveNumber.mutateAsync();
                queryClient.setQueryData(orderKeys.one(detail.id), detail);
                setNumberSaved(true);
            } catch (error) {
                setNumberError(stationErrorText(error));
                failed = true;
            }
        }
        for (const one of waiting) {
            place(one.key, { state: 'sending' });
            try {
                await attach.mutateAsync(one.file);
                place(one.key, { state: 'saved', reason: null });
            } catch (error) {
                place(one.key, { state: 'refused', reason: stationErrorText(error) });
                failed = true;
            }
        }
        setSaving(false);
        void queryClient.invalidateQueries({ queryKey: orderKeys.all });
        if (!failed) {
            toast.success(`ТТН додано до відправки № ${truck.number}`);
            onDone();
        }
    };

    return (
        <form
            noValidate
            aria-label={`ТТН відправки № ${truck.number} замовлення № ${truck.order.id}`}
            className="col-span-full flex flex-col gap-3 pt-2"
            onSubmit={(event) => {
                event.preventDefault();
                void save();
            }}
        >
            <Input
                label={`Номер ТТН, відправка № ${truck.number} замовлення № ${truck.order.id}`}
                inputSize="sm"
                maxLength={40}
                autoFocus
                autoComplete="off"
                value={number}
                onChange={(event) => {
                    setNumber(event.target.value);
                    setNumberSaved(false);
                    setEmpty(false);
                }}
                hint={numberSaved ? 'Номер збережено.' : 'До 40 символів.'}
                error={numberError ?? undefined}
                disabled={saving}
            />
            <div className="flex flex-col gap-2">
                <span className="overline">Файли ТТН</span>
                {files.length > 0 && (
                    <ul aria-label="Файли ТТН" className="m-0 flex list-none flex-col gap-2 p-0">
                        {files.map((one) => (
                            <li
                                key={one.key}
                                className={`flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border px-3 py-2 ${
                                    one.state === 'refused' ? 'border-danger/50' : 'border-line'
                                }`}
                            >
                                <span className="flex min-w-0 flex-1 basis-56 flex-col">
                                    <span className="font-semibold wrap-anywhere text-ink">
                                        {one.file.name}
                                    </span>
                                    <span className="text-xs text-ink-muted">{one.line}</span>
                                    {one.reason && (
                                        <span className="text-xs font-semibold text-danger">
                                            {one.reason}
                                        </span>
                                    )}
                                </span>
                                <span className={`text-xs font-semibold ${STATE_TONES[one.state]}`}>
                                    {STATE_WORDS[one.state]}
                                </span>
                                {(one.state === 'ready' || one.state === 'refused') && (
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        disabled={saving}
                                        aria-label={`Прибрати ${one.file.name}`}
                                        onClick={() =>
                                            setFiles((all) => all.filter((f) => f.key !== one.key))
                                        }
                                    >
                                        Прибрати
                                    </Button>
                                )}
                            </li>
                        ))}
                    </ul>
                )}
                <input
                    ref={picker}
                    type="file"
                    multiple
                    // A phone offers its camera for `image/*` beside its files.
                    accept="application/pdf,.pdf,image/*"
                    aria-label={`Файли ТТН відправки № ${truck.number}`}
                    className="sr-only"
                    onChange={(event) => void pick(event.target.files)}
                />
                <span>
                    <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={saving}
                        onClick={() => picker.current?.click()}
                    >
                        <Paperclip size={14} aria-hidden="true" />
                        Додати файли
                    </Button>
                </span>
                <span className="text-xs text-ink-muted">
                    PDF або фото, до 10 МБ кожен. Можна номер, файл або обидва.
                </span>
            </div>
            {empty && (
                <p role="alert" className="m-0 text-sm text-danger">
                    Впишіть номер ТТН або додайте файл.
                </p>
            )}
            <span className="flex flex-wrap gap-2">
                <Button type="submit" size="sm" isLoading={saving}>
                    Зберегти
                </Button>
                <Button type="button" size="sm" variant="ghost" disabled={saving} onClick={onDone}>
                    Не зараз
                </Button>
            </span>
        </form>
    );
}

/** «2 файли» with the clip: a press opens the one file, or lists them to open each. */
function ScanClip({ truck }: { truck: RegisterTruck }) {
    const [open, setOpen] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const files = truck.scan_files ?? [];
    const download = useMutation({
        mutationFn: (file: { id: number; filename: string }) =>
            ordersApi.downloadWaybill(truck.order.id, truck.id, file),
        onSuccess: () => setError(null),
        onError: (e) => setError(stationErrorText(e)),
    });
    const words = `${truck.scans} ${plural(truck.scans, 'файл', 'файли', 'файлів')}`;
    if (files.length === 0) {
        return (
            <span className="flex items-center gap-1 text-ink-muted">
                <Paperclip size={14} aria-hidden="true" />
                {words}
            </span>
        );
    }
    const only = files.length === 1 ? files[0] : undefined;
    return (
        <span className="flex flex-col items-start gap-1">
            <button
                type="button"
                className="flex min-h-8 items-center gap-1 font-semibold text-accent-text hover:underline @4xl:min-h-0"
                aria-expanded={only ? undefined : open}
                aria-label={
                    only
                        ? `Відкрити файл ТТН ${only.filename}`
                        : `Файли ТТН відправки № ${truck.number}: ${words}`
                }
                onClick={() => (only ? download.mutate(only) : setOpen((was) => !was))}
            >
                <Paperclip size={14} aria-hidden="true" />
                {words}
            </button>
            {open && !only && (
                <span className="flex flex-col items-start gap-1">
                    {files.map((file) => (
                        <button
                            key={file.id}
                            type="button"
                            className="text-left wrap-anywhere text-accent-text hover:underline"
                            onClick={() => download.mutate(file)}
                        >
                            {file.filename}
                        </button>
                    ))}
                </span>
            )}
            {error && <span className="text-xs text-danger">{error}</span>}
        </span>
    );
}

function Waybill({ truck }: { truck: RegisterTruck }) {
    if (!truck.waybill_number && truck.scans === 0) {
        return (
            <span className={truck.voided ? 'text-ink-muted' : 'font-semibold text-warning'}>
                не додано
            </span>
        );
    }
    return (
        <span className="flex flex-col items-start gap-1">
            {truck.waybill_number && (
                <span className="font-mono text-sm font-semibold wrap-anywhere text-ink">
                    {truck.waybill_number}
                </span>
            )}
            {truck.scans > 0 && <ScanClip truck={truck} />}
        </span>
    );
}

/**
 * One truck of the register («ЗВ-10»). A cancelled one stays, crossed out, with
 * who cancelled it and why, and its pieces are in no sum; a corrected count
 * says under the article what it was.
 */
export function TruckRow({
    truck,
    onOpenOrder,
    onEdit,
}: {
    truck: RegisterTruck;
    onOpenOrder: (id: number) => void;
    onEdit: (truck: RegisterTruck) => void;
}) {
    const [adding, setAdding] = useState(false);
    const lines = truckLines(truck);
    const history = historyLines(truck);
    const out = truck.voided ? 'text-ink-muted line-through' : 'text-ink';
    const closed = truck.order.status === 'cancelled';
    const owesPaper = !truck.waybill_number && truck.scans === 0;
    return (
        <div
            role="row"
            className={`flex flex-col gap-2 border-b border-line py-3 text-sm last:border-b-0 @4xl:items-start ${TRUCK_COLUMNS}`}
        >
            <span role="cell" className={`tabular-nums ${out}`}>
                <span className={truck.voided ? '' : 'font-semibold'}>
                    {truck.sent_at ? kyivDate(truck.sent_at) : 'день невідомий'}
                </span>{' '}
                <span className="text-ink-muted">
                    {truck.sent_at ? kyivClock(truck.sent_at) : ''}
                </span>
            </span>
            <span role="cell" className={`whitespace-nowrap ${out}`}>
                <span className="@4xl:hidden">Відправка </span>№{' '}
                <span className="font-mono tabular-nums">{truck.number}</span>
            </span>
            <span role="cell" className="min-w-0">
                <button
                    type="button"
                    onClick={() => onOpenOrder(truck.order.id)}
                    className={`min-h-8 text-left wrap-break-word hover:underline @4xl:min-h-0 ${out}`}
                >
                    <OrderNo id={truck.order.id} /> {truck.order.customer}
                </button>
            </span>
            <span role="cell" className="flex min-w-0 flex-col gap-1">
                {lines.map((line) => (
                    <span key={line.battery_id} className={truck.voided ? 'line-through' : ''}>
                        <ArticleName
                            batteryId={line.battery_id}
                            article={line.article}
                            quantity={lines.length > 1 ? pieces(line.was) : undefined}
                        />
                    </span>
                ))}
                {history.map((said) => (
                    <span key={said} className="wrap-break-word text-ink-muted">
                        {said}
                    </span>
                ))}
                {truck.note && <span className="wrap-break-word text-ink-muted">{truck.note}</span>}
            </span>
            <span
                role="cell"
                className={`whitespace-nowrap tabular-nums @4xl:text-right ${out} ${truck.voided ? '' : 'font-semibold'}`}
            >
                {pieces(linesTotal(lines))}
                <span className="@4xl:hidden"> шт</span>
            </span>
            <span role="cell" className="min-w-0">
                <span className="text-ink-muted @4xl:hidden">ТТН: </span>
                <Waybill truck={truck} />
            </span>
            <span role="cell" className="min-w-0 wrap-break-word text-ink-muted">
                <span className="@4xl:hidden">Відправив: </span>
                {truck.sent_by_name || 'не записано'}
            </span>
            <span role="cell" className="flex flex-wrap gap-2 @4xl:justify-end">
                {truck.voided ? null : closed ? (
                    <span className="text-ink-muted">замовлення скасовано</span>
                ) : (
                    <>
                        {owesPaper && !adding && (
                            <Button size="sm" variant="secondary" onClick={() => setAdding(true)}>
                                Додати ТТН
                            </Button>
                        )}
                        <Button
                            size="sm"
                            variant="secondary"
                            aria-label={`Змінити відправку № ${truck.number} замовлення № ${truck.order.id}`}
                            onClick={() => onEdit(truck)}
                        >
                            Змінити
                        </Button>
                    </>
                )}
            </span>
            {adding && <WaybillAdd truck={truck} onDone={() => setAdding(false)} />}
        </div>
    );
}
