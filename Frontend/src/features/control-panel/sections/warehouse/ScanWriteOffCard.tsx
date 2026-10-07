import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Switch } from '@/components/ui';

/**
 * «Списання за скануванням» on «Склад» («У-7», plan «Batch У», 02.10.2026).
 *
 * The switch makes the assembly scan write off the stock, so the sentence
 * beside it is the condition for turning it on — a count of the shelf first —
 * and, once on, what turning it off costs that day. No confirm dialog: the act
 * is undone by the same switch, and the words are where the decision is made.
 *
 * What turning it off costs is nothing taken at all (05.10.2026): the foreman's
 * book charges only the output a submit carries, and the panel's close sends
 * `work_logs: []` — output goes in through `POST /shift/{id}/log`, which
 * charges nothing. The sentence said the book would charge the day in full;
 * that path exists in the code and no client reaches it.
 *
 * While it is off a warning line says when in the day to turn it on (owner's
 * order, 05.10.2026): the scan writes off only the packs scanned after the
 * switch, so a morning's packs assembled before it are taken by nobody.
 *
 * Under it the days the scans wrote off, newest first: the packs and what they
 * took. A day with no scan write-off is absent — the list is a ledger, not a
 * calendar.
 */

const OFF_WORDS =
    'Увімкнути після інвентаризації: залишки на «Склад» мають бути звірені, інакше списання піде від неправильного числа.';
const TIMING_WORDS =
    'Вмикайте до першого скану дня: паки, зібрані до перемикання, скан уже не спише.';
const ON_WORDS =
    'Кожен пак на збиранні списує свої комплектуючі в момент сканування. Якщо вимкнути посеред дня, паки, зібрані після цього, не спише ніхто: книга бригадира зараз склад не списує.';

function dayWords(iso: string): string {
    const [, month, day] = iso.split('-');
    return `${day}.${month}`;
}

export function ScanWriteOffCard({ canWrite }: { canWrite: boolean }) {
    const queryClient = useQueryClient();
    const settings = useQuery({
        queryKey: directorKeys.warehouseSettings(),
        queryFn: directorApi.getWarehouseSettings,
    });
    const days = useQuery({
        queryKey: directorKeys.scanWriteOffs(),
        queryFn: directorApi.getScanWriteOffs,
    });
    const flip = useMutation({
        mutationFn: (on: boolean) => directorApi.putWarehouseSettings(on),
        onSuccess: (data) => queryClient.setQueryData(directorKeys.warehouseSettings(), data),
    });

    const on = settings.data?.auto_spend_by_scan ?? false;

    return (
        <section className="flex flex-col gap-4 rounded-lg border border-surface-raised bg-surface p-5">
            {settings.isError ? (
                <p role="alert" className="text-sm text-danger">
                    Не вдалося прочитати налаштування складу. Оновіть сторінку.
                </p>
            ) : (
                <Switch
                    checked={on}
                    disabled={!canWrite || settings.isLoading || flip.isPending}
                    onChange={(next) => flip.mutate(next)}
                    label="Списання за скануванням на збиранні"
                    description={on ? ON_WORDS : OFF_WORDS}
                />
            )}
            {settings.isSuccess && !on && (
                <p className="m-0 text-sm font-semibold text-warning">{TIMING_WORDS}</p>
            )}
            {flip.isError && (
                <p role="alert" className="text-sm text-danger">
                    {flip.error instanceof Error
                        ? flip.error.message
                        : 'Перемикач не збережено — спробуйте ще раз.'}
                </p>
            )}
            {!canWrite && (
                <p className="text-xs text-ink-muted">
                    Перемикає той, хто керує складом (керівник зміни, директор або програміст).
                </p>
            )}

            {days.data && days.data.length > 0 && (
                <div className="flex flex-col gap-2">
                    <h3 className="m-0 text-sm font-semibold text-ink">Списано за сканами</h3>
                    <ul className="m-0 flex list-none flex-col gap-1 p-0">
                        {days.data.map((entry) => (
                            <li key={entry.day} className="text-sm text-ink-muted tnum">
                                <span className="font-semibold text-ink">
                                    {`${dayWords(entry.day)}: ${entry.packs} шт`}
                                </span>
                                {' → '}
                                {entry.materials
                                    .map((row) => `${row.name} ${row.amount} ${row.unit}`)
                                    .join(', ')}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </section>
    );
}
