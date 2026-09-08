import { useRef, useState } from 'react';
import { FileSpreadsheet, Upload } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { directorApi, type ImportReport, type ImportRow } from '@/api/director.api';
import { directorKeys, foremanKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Collapsible,
    EmptyState,
    Spinner,
    useConfirm,
    useToast,
    type BadgeTone,
} from '@/components/ui';
import { plural } from '@/lib/plural';

/** What Excel calls its own format, so the picker offers nothing else. */
const ACCEPT = '.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

const ACTION_LABELS: Record<ImportRow['action'], string> = {
    create: 'Створити',
    update: 'Оновити',
    skip: 'Без змін',
    error: 'Помилка',
};

const ACTION_TONES: Record<ImportRow['action'], BadgeTone> = {
    create: 'success',
    update: 'accent',
    skip: 'neutral',
    error: 'danger',
};

/**
 * A stored value as a table cell reads it.
 *
 * `null` is «порожньо» and not an empty cell, because the whole point of the
 * «старе → нове» column is to show what is being replaced: a blank on the left
 * and a value on the right could be read as a column that was never there.
 *
 * The three types are spelled out rather than passed to `String`: a card column
 * holds a string, a number or a boolean, and anything else arriving here is a
 * column that has changed shape on the server. «[object Object]» in a preview
 * row is worse than a dash, because it looks like a value.
 */
function shown(value: unknown): string {
    if (value === null || value === undefined || value === '') return 'порожньо';
    if (typeof value === 'boolean') return value ? 'так' : 'ні';
    if (typeof value === 'string') return value;
    if (typeof value === 'number') return String(value);
    return '—';
}

interface ImportPanelProps {
    /** manage_system: what the import route asks for. */
    canManage: boolean;
}

/**
 * «Імпорт» — a catalogue spreadsheet read onto the cards («Ж-3»).
 *
 * Two calls with one file, and the first of them is what makes this safe: the
 * file is uploaded, the server says what it WOULD do row by row, and only then
 * is there a button that does it. A single-step import over a catalogue this
 * one writes into would be a screen from which hundreds of cards can be
 * created by accident, and there would be nothing to compare afterwards.
 *
 * The preview is thrown away when the file changes, and «Застосувати» sends
 * the file again rather than the report. The server plans it a second time
 * from the bytes for the same reason: between the two calls somebody may have
 * created one of these cards by hand.
 */
export default function ImportPanel({ canManage }: ImportPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const picker = useRef<HTMLInputElement>(null);
    const [file, setFile] = useState<File | null>(null);
    const [report, setReport] = useState<ImportReport | null>(null);

    const preview = useMutation({
        mutationFn: (chosen: File) => directorApi.importBatteries(chosen, true),
        onSuccess: (data) => setReport(data),
        onError: (error: Error) => {
            setReport(null);
            toast.error(error.message, 6000);
        },
    });

    const write = useMutation({
        mutationFn: (chosen: File) => directorApi.importBatteries(chosen, false),
        onSuccess: async (data) => {
            setReport(data);
            // Every list that shows a card, a cell or the foreman's picker: an
            // import can create an article somebody is meant to start building
            // this shift, and a stale picker is a shift entered against the
            // wrong name.
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: directorKeys.batteries() }),
                queryClient.invalidateQueries({ queryKey: directorKeys.cells() }),
                queryClient.invalidateQueries({ queryKey: foremanKeys.activeBatteries() }),
            ]);
            toast.success(
                `Імпорт завершено: створено ${data.totals.create}, оновлено ${data.totals.update}, ` +
                    `без змін ${data.totals.skip}, з помилками ${data.totals.error}`,
                8000,
            );
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const busy = preview.isPending || write.isPending;

    const choose = (chosen: File) => {
        setFile(chosen);
        setReport(null);
        preview.mutate(chosen);
    };

    const apply = async () => {
        if (!file || !report) return;
        const totals = report.totals;
        const ok = await confirm({
            title: 'Застосувати імпорт?',
            message:
                `Буде створено ${totals.create} ${plural(totals.create, 'картку', 'картки', 'карток')}, ` +
                `оновлено ${totals.update}. Рядків без змін — ${totals.skip}, ` +
                `з помилками — ${totals.error}: вони не імпортуються.` +
                ' Скасувати імпорт після цього не можна — виправляти доведеться в картках.',
            requireText: 'ЗАСТОСУВАТИ',
            confirmLabel: 'Застосувати',
            danger: true,
        });
        if (ok) write.mutate(file);
    };

    // What the file did, or what it would do — the same table for both, so the
    // sentence above it has to say which.
    const applied = write.isSuccess && report !== null;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <FileSpreadsheet size={16} aria-hidden="true" />
                        Імпорт із таблиці
                    </span>
                }
                subtitle="Книга Excel (.xlsx) із колонкою «Артикул». Спершу показує, що зміниться."
            />

            <div className="mt-4 flex flex-col gap-4">
                {canManage ? (
                    <div className="flex flex-wrap items-center gap-3">
                        {/* Hidden and driven by the button, the way MediaPanel
                            drives its two: a bare file control draws an
                            unstyled OS widget with an English «No file chosen»
                            beside it, on a screen that is Ukrainian
                            everywhere else. */}
                        <input
                            ref={picker}
                            type="file"
                            accept={ACCEPT}
                            aria-label="Книга Excel із каталогом батарей"
                            className="hidden"
                            onChange={(event) => {
                                const chosen = event.target.files?.[0];
                                // Cleared, or choosing the same file again
                                // after a refusal fires no change event and
                                // the button looks broken.
                                event.target.value = '';
                                if (chosen) choose(chosen);
                            }}
                        />
                        <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            disabled={busy}
                            onClick={() => picker.current?.click()}
                        >
                            <Upload size={16} aria-hidden="true" />
                            Вибрати книгу
                        </Button>

                        {file && <span className="text-sm text-ink-muted">{file.name}</span>}
                        {busy && <Spinner size="sm" />}
                    </div>
                ) : (
                    <p className="text-sm text-ink-muted">
                        Імпорт доступний власникам права «Керування системою».
                    </p>
                )}

                {report === null && !busy && (
                    <EmptyState
                        title="Книгу не вибрано"
                        description="Оберіть .xlsx — жоден рядок не запишеться, доки ви не натиснете «Застосувати»."
                    />
                )}

                {report !== null && (
                    <>
                        <p className="text-sm">
                            {applied ? 'Записано з аркуша' : 'Прочитано з аркуша'}{' '}
                            <span className="font-semibold">«{report.sheet}»</span>, заголовок у
                            рядку {report.header_row}. {applied ? 'Створено' : 'Буде створено'}{' '}
                            {report.totals.create}, {applied ? 'оновлено' : 'оновлено'}{' '}
                            {report.totals.update}, без змін {report.totals.skip}, з помилками{' '}
                            {report.totals.error}.
                        </p>

                        {(report.unknown_columns.length > 0 ||
                            report.ignored_columns.length > 0 ||
                            report.unresolved_cells.length > 0) && (
                            <Collapsible
                                storageKey="battery_import_columns"
                                title="Колонки, які не записуються"
                                badge={
                                    <span className="text-sm text-ink-muted">
                                        ·{' '}
                                        {report.unknown_columns.length +
                                            report.ignored_columns.length}
                                    </span>
                                }
                            >
                                <div className="flex flex-col gap-2 text-sm">
                                    {report.ignored_columns.map((column) => (
                                        <p key={column.header}>
                                            <span className="font-semibold">{column.header}</span> —{' '}
                                            {column.reason}
                                        </p>
                                    ))}
                                    {report.unknown_columns.length > 0 && (
                                        <p>
                                            <span className="font-semibold">Невідомі колонки:</span>{' '}
                                            {report.unknown_columns.join(', ')} — імпортер їх не
                                            розпізнав і нічого з них не записує.
                                        </p>
                                    )}
                                    {report.unresolved_cells.length > 0 && (
                                        <p>
                                            <span className="font-semibold">
                                                Немає в довіднику елементів:
                                            </span>{' '}
                                            {report.unresolved_cells.join(', ')} — картку буде
                                            створено, але конструктор залишиться незаповненим.
                                            Додайте елемент у вкладці «Елементи» й повторіть імпорт.
                                        </p>
                                    )}
                                </div>
                            </Collapsible>
                        )}

                        {/* One of the five columns holds whole sentences, so
                            the table scrolls inside its own box rather than
                            pushing the panel sideways on a laptop. */}
                        <div className="overflow-x-auto">
                            <table className="w-full border-collapse text-sm">
                                <thead>
                                    <tr className="border-b border-line">
                                        <th className="px-3 py-2 text-left font-semibold">Рядок</th>
                                        <th className="px-3 py-2 text-left font-semibold">
                                            Артикул
                                        </th>
                                        <th className="px-3 py-2 text-left font-semibold">Дія</th>
                                        <th className="px-3 py-2 text-left font-semibold">Зміни</th>
                                        <th className="px-3 py-2 text-left font-semibold">
                                            Попередження
                                        </th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {report.rows.map((row) => (
                                        <tr key={row.row} className="border-b border-line">
                                            <td className="px-3 py-2 tabular-nums align-top">
                                                {row.row}
                                            </td>
                                            <td className="px-3 py-2 align-top font-mono text-xs">
                                                {row.article || '—'}
                                            </td>
                                            <td className="px-3 py-2 align-top">
                                                <Badge tone={ACTION_TONES[row.action]} size="sm">
                                                    {ACTION_LABELS[row.action]}
                                                </Badge>
                                            </td>
                                            <td className="px-3 py-2 align-top">
                                                {row.error !== null ? (
                                                    <span className="text-danger">{row.error}</span>
                                                ) : row.changes.length === 0 ? (
                                                    <span className="text-ink-muted">—</span>
                                                ) : (
                                                    <ul className="flex flex-col gap-0.5">
                                                        {row.changes.map((change) => (
                                                            <li key={change.field}>
                                                                {change.label_uk}:{' '}
                                                                <span className="text-ink-muted">
                                                                    {shown(change.old)}
                                                                </span>{' '}
                                                                → {shown(change.new)}
                                                            </li>
                                                        ))}
                                                    </ul>
                                                )}
                                            </td>
                                            <td className="px-3 py-2 align-top text-ink-muted">
                                                {row.warnings.length === 0
                                                    ? '—'
                                                    : row.warnings.join('; ')}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>

                        {canManage && !applied && (
                            <div className="flex flex-wrap items-center gap-3">
                                <Button
                                    type="button"
                                    variant="primary"
                                    disabled={
                                        busy || report.totals.create + report.totals.update === 0
                                    }
                                    onClick={() => void apply()}
                                >
                                    Застосувати
                                </Button>
                                {report.totals.create + report.totals.update === 0 && (
                                    <span className="text-sm text-ink-muted">
                                        Ця книга нічого не змінює — застосовувати нічого.
                                    </span>
                                )}
                            </div>
                        )}
                    </>
                )}
            </div>
        </Card>
    );
}
