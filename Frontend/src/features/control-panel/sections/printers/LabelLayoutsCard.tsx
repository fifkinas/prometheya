import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { labelLayoutsApi, type LayoutRoll } from '@/api/labelLayouts.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Card, Skeleton } from '@/components/ui';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import AddRollLayoutForm from './AddRollLayoutForm';
import LabelLayoutEditor from './LabelLayoutEditor';

/**
 * «Макети наклейок» («П-9»): what stands where on the unit label and the two
 * battery stickers, one row per kind and roll the plant prints it on.
 *
 * The editor opens in place of the list rather than in a dialog: a canvas, a
 * column of fields and a table of versions are a screen of their own, and a
 * modal over a modal is where a dropped draft goes unnoticed. After a save the
 * list comes back with the new version on its row — the change, said by the
 * thing it changed.
 *
 * Under the list, «Додати макет для іншого рулону» («П-9b») opens the same
 * editor on a roll the list does not show — one no card holds yet.
 */
export default function LabelLayoutsCard() {
    const [editing, setEditing] = useState<{ kind: string; roll: LayoutRoll } | null>(null);
    const { data, isLoading, error } = useQuery({
        queryKey: staffKeys.labelLayouts(),
        queryFn: labelLayoutsApi.list,
    });
    const rows = data?.rows ?? [];
    // The kinds the list already names, in its order: the band offers no kind
    // the plant has no row for.
    const kinds = rows.filter(
        (row, index) => rows.findIndex((other) => other.kind === row.kind) === index,
    );

    return (
        <Card padding="lg" className="mt-6">
            <h3 className="mb-1 text-lg font-semibold tracking-tight text-ink">Макети наклейок</h3>
            <p className="mb-4 text-sm text-ink-muted">
                Що де стоїть на етикетці виробу й наклейках батареї. Поля вмикаються і перетягуються
                мишею; збережений макет друкується з наступної наклейки, а кожну збережену версію
                можна повернути.
            </p>

            {editing ? (
                <LabelLayoutEditor
                    kind={editing.kind}
                    roll={editing.roll}
                    onClose={() => setEditing(null)}
                />
            ) : isLoading ? (
                <Skeleton className="h-24 w-full" />
            ) : error ? (
                <p className="text-sm text-danger">
                    Не вдалося завантажити макети: {error.message}
                </p>
            ) : (
                <>
                    <ul className="flex flex-col divide-y divide-line">
                        {rows.map((row) => {
                            const machines = row.printers
                                .map((printer) => printer.label_uk)
                                .join(', ');
                            return (
                                <li
                                    key={`${row.kind}-${row.roll.w}-${row.roll.h}`}
                                    className="flex flex-wrap items-center justify-between gap-3 py-3"
                                >
                                    <span className="flex min-w-0 flex-col gap-0.5">
                                        <span className="text-sm font-semibold text-ink">
                                            {row.label_uk} · рулон {row.roll.w} × {row.roll.h}
                                        </span>
                                        <span className="text-xs text-ink-muted">
                                            {machines || 'Зараз жоден принтер не тримає цей рулон'}
                                        </span>
                                        <span className="text-sm text-ink">
                                            {row.active
                                                ? `Версія ${row.active.version} — ${row.active.created_by_name ?? 'невідомо хто'}, ${row.active.created_at ? formatKyivMoment(row.active.created_at) : '—'}`
                                                : row.versions > 0
                                                  ? `Як у коді (збережених версій: ${row.versions})`
                                                  : 'Як у коді'}
                                        </span>
                                    </span>
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        onClick={() =>
                                            setEditing({ kind: row.kind, roll: row.roll })
                                        }
                                    >
                                        Редагувати
                                    </Button>
                                </li>
                            );
                        })}
                    </ul>
                    <AddRollLayoutForm
                        kinds={kinds}
                        rolls={data?.rolls ?? []}
                        onOpen={(kind, roll) => setEditing({ kind, roll })}
                    />
                </>
            )}
        </Card>
    );
}
