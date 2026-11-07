import { useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { DoorOpen, FileSpreadsheet, Upload } from 'lucide-react';

import { doorApi, type DoorImportResult, type DoorRow } from '@/api/door.api';
import { doorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Input,
    Skeleton,
    useToast,
} from '@/components/ui';
import { daysInRange, todayKyivISO } from '@/lib/date';
import { compareWorkers } from '@/lib/roles';
import { clockOf, duration, markWords } from './doorLine';

/**
 * «Прохідна» («ХК-6», design §6): who came through the terminal on a date,
 * when they came and left, how long they were at the plant, the breaks inside
 * that, the net — and the foreman's mark beside it, read-only. The door never
 * changes the mark (decision D6); the column is there so a gap between the two
 * is seen, not settled.
 *
 * Rank 5 and the right of the live attendance board (decision D9). The import
 * of a portal export and the Excel are on the tab because they are about the
 * same rows; the import needs «Керування системою».
 */

const MAX_EXCEL_DAYS = 92;
const ACCEPT =
    '.xlsx,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv';
const DIRECTION_WORDS: Record<string, string> = { in: 'вхід', out: 'вихід', unknown: 'прохід' };

const dayWords = (iso: string) => iso.split('-').reverse().join('.');
const monthStart = (iso: string) => `${iso.slice(0, 8)}01`;

function stateBadge(row: DoorRow) {
    if (!row.presence) {
        return row.mark?.is_present ? (
            <Badge tone="warning" size="sm">
                подій немає
            </Badge>
        ) : null;
    }
    if (row.presence.status === 'at_work') {
        return (
            <Badge tone="success" size="sm">
                на заводі
            </Badge>
        );
    }
    if (row.presence.status === 'no_exit') {
        return (
            <Badge tone="warning" size="sm">
                без виходу
            </Badge>
        );
    }
    return null;
}

function EventsCell({ row }: { row: DoorRow }) {
    const count = row.presence?.events_count ?? 0;
    if (!count) return <span className="text-ink-muted">0</span>;
    return (
        <details>
            <summary className="cursor-pointer tabular-nums">{count}</summary>
            <ul className="m-0 mt-1 list-none p-0 text-xs text-ink-muted">
                {row.events.map((event, i) => (
                    <li key={`${event.at ?? ''}-${i}`} className="whitespace-nowrap">
                        {clockOf(event.at)} {DIRECTION_WORDS[event.direction] ?? event.direction}
                        {event.device ? ` · ${event.device}` : ''}
                    </li>
                ))}
            </ul>
        </details>
    );
}

function ImportDoor({ onWritten }: { onWritten: (result: DoorImportResult) => void }) {
    const toast = useToast();
    const picker = useRef<HTMLInputElement>(null);
    const [file, setFile] = useState<File | null>(null);
    const [preview, setPreview] = useState<DoorImportResult | null>(null);

    const dry = useMutation({
        mutationFn: (chosen: File) => doorApi.importExport(chosen, true),
        onSuccess: (result) => setPreview(result),
        onError: (error: Error) => {
            setFile(null);
            toast.error(error.message || 'Не вдалося прочитати файл', 6000);
        },
    });
    const write = useMutation({
        mutationFn: (chosen: File) => doorApi.importExport(chosen, false),
        onSuccess: (result) => {
            setFile(null);
            setPreview(null);
            onWritten(result);
            toast.success(`Імпорт записано: ${result.message}`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося записати імпорт', 6000),
    });
    const busy = dry.isPending || write.isPending;
    const toAdd = preview ? preview.rows - preview.existing : 0;

    return (
        <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-3">
                <input
                    ref={picker}
                    type="file"
                    accept={ACCEPT}
                    aria-label="Вивантаження подій з порталу Hik-Connect"
                    className="hidden"
                    onChange={(event) => {
                        const chosen = event.target.files?.[0];
                        event.target.value = '';
                        if (!chosen) return;
                        setFile(chosen);
                        setPreview(null);
                        dry.mutate(chosen);
                    }}
                />
                <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={busy}
                    isLoading={dry.isPending}
                    onClick={() => picker.current?.click()}
                >
                    <Upload size={16} aria-hidden="true" />
                    Імпортувати вивантаження порталу
                </Button>
                {file && <span className="text-sm text-ink-muted">{file.name}</span>}
            </div>
            {preview && file && (
                <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line px-3 py-2 text-sm">
                    <span className="text-ink">У файлі: {preview.message}</span>
                    <Button
                        type="button"
                        variant="success"
                        size="sm"
                        disabled={toAdd <= 0}
                        isLoading={write.isPending}
                        onClick={() => write.mutate(file)}
                    >
                        {toAdd > 0 ? `Записати нових подій: ${toAdd}` : 'Нових подій немає'}
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={write.isPending}
                        onClick={() => {
                            setFile(null);
                            setPreview(null);
                        }}
                    >
                        Не записувати
                    </Button>
                </div>
            )}
        </div>
    );
}

export default function DoorTab({ canImport }: { canImport: boolean }) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const today = todayKyivISO();
    const [day, setDay] = useState(today);
    const [from, setFrom] = useState(monthStart(today));
    const [to, setTo] = useState(today);
    const [lastImport, setLastImport] = useState<string | null>(null);

    const { data, isLoading, isError, error } = useQuery({
        queryKey: doorKeys.day(day),
        queryFn: () => doorApi.getDay(day),
        enabled: Boolean(day),
        // The day fills while people walk in; a minute is the board's cadence.
        refetchInterval: day === today ? 60_000 : false,
    });

    const rows = useMemo(
        () =>
            [...(data?.rows ?? [])].sort((a, b) =>
                compareWorkers(
                    { id: a.worker_id, full_name: a.full_name, spec_order: a.spec_order },
                    { id: b.worker_id, full_name: b.full_name, spec_order: b.spec_order },
                ),
            ),
        [data],
    );

    const span = from && to ? daysInRange(from, to) : 0;
    const excelRefusal =
        !from || !to
            ? 'Оберіть початок і кінець періоду'
            : to < from
              ? 'Кінець періоду раніше за початок'
              : span > MAX_EXCEL_DAYS
                ? `Період — до ${MAX_EXCEL_DAYS} днів, зараз ${span}`
                : null;

    const excel = useMutation({
        mutationFn: () => doorApi.downloadExcel(from, to),
        onError: (e: Error) => toast.error(e.message || 'Не вдалося сформувати Excel', 6000),
    });

    const importDoor = canImport ? (
        <ImportDoor
            onWritten={(result) => {
                setLastImport(result.message);
                void queryClient.invalidateQueries({ queryKey: doorKeys.all });
            }}
        />
    ) : null;

    return (
        <div className="flex flex-col gap-4">
            <Card padding="lg">
                <CardHeader
                    title={
                        <span className="flex items-center gap-2">
                            <DoorOpen size={16} aria-hidden="true" />
                            Прохідна
                        </span>
                    }
                    subtitle="Час з термінала Hik-Connect поруч із відміткою бригадира. Відмітку прохідна не змінює."
                />
                <div className="mt-4 flex flex-wrap items-end gap-4">
                    <div className="w-44">
                        <Input
                            type="date"
                            label="Дата"
                            value={day}
                            max={today}
                            onChange={(event) => setDay(event.target.value)}
                        />
                    </div>
                    {importDoor}
                </div>
                {lastImport && (
                    <p className="m-0 mt-2 text-sm text-ink-muted">Останній імпорт: {lastImport}</p>
                )}
            </Card>

            <Card padding="lg" className="min-w-0">
                {isLoading && <Skeleton lines={8} />}

                {isError && !data && (
                    <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                        Не вдалося прочитати прохідну за {dayWords(day)}:{' '}
                        {(error as Error | null)?.message || 'сервер не відповів'}. Оновіть
                        сторінку.
                    </p>
                )}

                {data && rows.length === 0 && (
                    <EmptyState
                        title={`За ${dayWords(data.day)} подій з прохідної немає`}
                        description={
                            canImport
                                ? 'Поки портал не підключено, події можна внести з його вивантаження за день.'
                                : 'Поки портал не підключено, події вносить власник права «Керування системою» з вивантаження порталу.'
                        }
                    />
                )}

                {data && rows.length > 0 && (
                    <div className="relative overflow-x-auto">
                        <table className="w-full border-collapse text-sm">
                            <thead>
                                <tr className="border-b border-line text-left">
                                    <th className="px-3 py-2 font-semibold">ПІБ</th>
                                    <th className="px-3 py-2 font-semibold">Посада</th>
                                    <th className="px-3 py-2 font-semibold">Прийшов</th>
                                    {/* `last_out` is the day's last pass, and the plant's one
                                        terminal reads entries only: it is the last entry, not a
                                        departure, so the header says so. */}
                                    <th className="px-3 py-2 font-semibold">Останній прохід</th>
                                    <th className="px-3 py-2 font-semibold">На заводі</th>
                                    <th className="px-3 py-2 font-semibold">Перерви</th>
                                    <th className="px-3 py-2 font-semibold">Чисто</th>
                                    <th className="px-3 py-2 font-semibold">Подій</th>
                                    <th className="px-3 py-2 font-semibold">Відмічено</th>
                                    <th className="px-3 py-2 font-semibold">
                                        <span className="sr-only">Стан</span>
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row) => {
                                    const p = row.presence;
                                    return (
                                        <tr
                                            key={row.worker_id}
                                            className="border-b border-line align-top"
                                        >
                                            <td className="px-3 py-2 text-ink">{row.full_name}</td>
                                            <td className="px-3 py-2 text-ink-muted">
                                                {row.post || '—'}
                                            </td>
                                            <td className="px-3 py-2 tabular-nums">
                                                {p ? clockOf(p.first_in) : '—'}
                                            </td>
                                            <td className="px-3 py-2 tabular-nums">
                                                {p?.status === 'closed' ? clockOf(p.last_out) : '—'}
                                            </td>
                                            <td className="px-3 py-2 tabular-nums">
                                                {duration(p?.span_minutes)}
                                            </td>
                                            <td className="px-3 py-2 tabular-nums">
                                                {duration(p?.break_minutes)}
                                            </td>
                                            <td className="px-3 py-2 tabular-nums font-semibold">
                                                {duration(p?.net_minutes)}
                                            </td>
                                            <td className="px-3 py-2">
                                                <EventsCell row={row} />
                                            </td>
                                            <td className="px-3 py-2 tabular-nums">
                                                {markWords(row.mark)}
                                            </td>
                                            <td className="px-3 py-2">{stateBadge(row)}</td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </Card>

            {data && data.unknown.length > 0 && (
                <Card padding="lg" className="min-w-0">
                    <CardHeader
                        title="Невідомі особи"
                        subtitle="Події з термінала, для яких в ERP немає людини. Коли людину буде пов'язано в Hik-Connect, її події перейдуть до неї самі."
                    />
                    <div className="relative mt-3 overflow-x-auto">
                        <table className="w-full border-collapse text-sm">
                            <thead>
                                <tr className="border-b border-line text-left">
                                    <th className="px-3 py-2 font-semibold">
                                        Ідентифікатор у порталі
                                    </th>
                                    <th className="px-3 py-2 font-semibold">Подій</th>
                                    <th className="px-3 py-2 font-semibold">Перша</th>
                                    <th className="px-3 py-2 font-semibold">Остання</th>
                                </tr>
                            </thead>
                            <tbody>
                                {data.unknown.map((person) => (
                                    <tr key={person.hik_person_id} className="border-b border-line">
                                        <td className="px-3 py-2 font-mono text-xs">
                                            {person.hik_person_id}
                                        </td>
                                        <td className="px-3 py-2 tabular-nums">{person.events}</td>
                                        <td className="px-3 py-2 tabular-nums">
                                            {person.first_at
                                                ? `${dayWords(person.first_at.slice(0, 10))} ${clockOf(person.first_at)}`
                                                : '—'}
                                        </td>
                                        <td className="px-3 py-2 tabular-nums">
                                            {person.last_at
                                                ? `${dayWords(person.last_at.slice(0, 10))} ${clockOf(person.last_at)}`
                                                : '—'}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </Card>
            )}

            <Card padding="lg">
                <CardHeader
                    title={
                        <span className="flex items-center gap-2">
                            <FileSpreadsheet size={16} aria-hidden="true" />
                            Excel за період
                        </span>
                    }
                    subtitle={`Один рядок на людину на день, до ${MAX_EXCEL_DAYS} днів`}
                />
                <div className="mt-4 flex flex-wrap items-end gap-4">
                    <div className="w-44">
                        <Input
                            type="date"
                            label="Від"
                            value={from}
                            max={today}
                            onChange={(e) => setFrom(e.target.value)}
                        />
                    </div>
                    <div className="w-44">
                        <Input
                            type="date"
                            label="До"
                            value={to}
                            max={today}
                            onChange={(e) => setTo(e.target.value)}
                        />
                    </div>
                    <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        disabled={excelRefusal !== null}
                        isLoading={excel.isPending}
                        onClick={() => excel.mutate()}
                    >
                        Завантажити Excel
                    </Button>
                </div>
                {excelRefusal && <p className="m-0 mt-2 text-sm text-ink-muted">{excelRefusal}</p>}
            </Card>
        </div>
    );
}
