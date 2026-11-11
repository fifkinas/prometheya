import { useState } from 'react';

import { Button, useConfirm, useToast } from '@/components/ui';
import { formatStartDate } from '@/lib/date';

import type { OfflineReportRow } from './useOfflineShiftReplay';

/** The row's sentence. No payroll number and no name for another's report. */
function rowWords(row: OfflineReportRow): string {
    const day = formatStartDate(row.payload.shift_date);
    if (row.owner === 'other') {
        return `На цьому пристрої є ненадісланий звіт іншого бригадира за ${day}. Він надішлеться, коли той бригадир відкриє тут свою панель.`;
    }
    if (row.state === 'refused') {
        return `Сервер не прийняв збережений звіт за ${day}: ${row.message ?? ''}`;
    }
    return `Звіт за ${day} збережено на цьому пристрої й ще не надіслано. Надішлеться сам, коли з’явиться мережа.`;
}

/**
 * What waits in this device's offline queue, at the top of the book («СК-43»).
 *
 * A close with no network draws the shift as closed, and until this line
 * nothing on any screen said the report had not reached the server — the
 * foreman went home believing the crew's day was handed in. One row per
 * queued report, nothing at all when the queue is empty. The look is the
 * book's own inline warning (`OtherMarkLine`): the same tint, edge and size.
 *
 * Only a report the server refused can be taken off the device, and only
 * through the confirm: the server holds no copy of it.
 */
export default function OfflineShiftNotice({
    rows,
    onRetry,
    onRemove,
}: {
    rows: OfflineReportRow[];
    onRetry: (row: OfflineReportRow) => void;
    onRemove: (row: OfflineReportRow) => Promise<void>;
}) {
    const confirm = useConfirm();
    const toast = useToast();
    const [removing, setRemoving] = useState<string | null>(null);

    if (rows.length === 0) return null;

    const remove = async (row: OfflineReportRow) => {
        const day = formatStartDate(row.payload.shift_date);
        const ok = await confirm({
            title: `Прибрати звіт за ${day} з цього пристрою?`,
            message:
                'На сервері цього звіту немає. Якщо зміну за цей день уже здано інакше — ' +
                'нічого не втратиться; якщо ні — явку доведеться внести заново.',
            confirmLabel: 'Прибрати звіт',
            danger: true,
        });
        if (!ok) return;
        setRemoving(row.key);
        try {
            await onRemove(row);
        } catch {
            // The row stays, so the screen already says the report is there.
            toast.error(
                `Не вдалося прибрати звіт за ${day}: сховище браузера не відповіло. ` +
                    'Перезавантажте сторінку й спробуйте ще раз.',
            );
        } finally {
            setRemoving(null);
        }
    };

    return (
        <div role="status" className="flex flex-col gap-2">
            {rows.map((row) => (
                <div
                    key={row.key}
                    data-offline-report={row.owner === 'own' ? row.state : 'other'}
                    className="flex flex-col gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm sm:flex-row sm:items-center sm:justify-between"
                >
                    <p className="min-w-0 text-ink">{rowWords(row)}</p>
                    {row.owner === 'own' && row.state === 'refused' && (
                        <div className="flex shrink-0 flex-wrap gap-2">
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => onRetry(row)}
                            >
                                Надіслати ще раз
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                isLoading={removing === row.key}
                                disabled={removing === row.key}
                                onClick={() => void remove(row)}
                            >
                                Прибрати з пристрою
                            </Button>
                        </div>
                    )}
                </div>
            ))}
        </div>
    );
}
