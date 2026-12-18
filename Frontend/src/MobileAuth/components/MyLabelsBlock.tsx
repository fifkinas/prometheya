import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { LabelSweepResult } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { Button, Card, StatCard, useConfirm } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';
import { serialForPeople } from '@/lib/serial';

/** Accusative after a number: «викинути 1 етикетку», «2 етикетки», «5 етикеток». */
const labelsWord = (n: number) => plural(n, 'етикетку', 'етикетки', 'етикеток');

interface MyLabelsBlockProps {
    /** The day «Дані за день» is showing — this card follows it, like the block below. */
    day: string;
}

/**
 * «Етикетки виробів»: the paper this person printed on one day, and what became
 * of each sticker («П-8», 20.09.2026).
 *
 * It stands above «Виробництво за сканами» rather than inside it because the two
 * count different things. That block counts work done — scans credited to
 * whoever was bound to the bench at the time. This one counts labels minted: two
 * hundred stickers printed before the shift are two hundred blanks, and the pack
 * somebody else scanned off one of them is that person's work, not this one's.
 *
 * The slices are cut by what happened to the label, and they add up to
 * «Надруковано»: scanned on the assembly bench, binned, erased for good, or
 * still lying on the table. Only the last of those can be acted on here, and the
 * action is a bin rather than a delete — a binned number is refused at every
 * bench and the foreman can hand it back.
 */
export function MyLabelsBlock({ day }: MyLabelsBlockProps) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();

    /** The same key «Виробництво за сканами» reads — one request, two blocks. */
    const production = useQuery({
        queryKey: authKeys.myProduction(day),
        queryFn: () => authApi.getMyProduction(day),
        staleTime: 30_000,
    });

    const [picking, setPicking] = useState(false);
    const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
    const [swept, setSwept] = useState<LabelSweepResult | null>(null);

    const discard = useMutation({
        mutationFn: (serials: string[]) => authApi.discardMyLabels(day, serials),
        onSuccess: (result) => {
            setSwept(result);
            setPicking(false);
            setTicked(new Set());
            void queryClient.invalidateQueries({ queryKey: authKeys.myProduction(day) });
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            // The bench draws the same serials from its own read, and this card
            // does not know which run they came from — so the whole prefix goes.
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
        },
    });

    // A failed request gets one error card, and it belongs to the block below:
    // both blocks are the same request, and two red cards would read as two
    // faults.
    if (production.isPending || production.isError) return null;

    const { labels, printed_by_battery: byBattery } = production.data;

    // «Надруковано» is the total — a binned or erased label keeps its place in
    // it — so zero means there is no paper to talk about at all.
    if (labels.printed === 0) return null;

    const slices = [
        { key: 'scanned', label: 'Відскановано на збиранні', value: labels.scanned },
        { key: 'unused', label: 'Не відскановано', value: labels.unused },
        { key: 'discarded', label: 'Викинуто', value: labels.discarded },
        { key: 'erased', label: 'Стерто назавжди', value: labels.erased },
    ].filter(({ value }) => value > 0);

    const chosen = labels.unused_serials.filter((serial) => ticked.has(serial));

    const toggle = (serial: string) =>
        setTicked((current) => {
            const next = new Set(current);
            if (!next.delete(serial)) next.add(serial);
            return next;
        });

    // Everything is ticked on open: the person pressed the button because the
    // whole handful is going in the bin, and unticking one is the exception.
    const openPicker = () => {
        setSwept(null);
        discard.reset();
        setTicked(new Set(labels.unused_serials));
        setPicking(true);
    };

    const closePicker = () => {
        setPicking(false);
        setTicked(new Set());
    };

    const askAndDiscard = async () => {
        const n = chosen.length;
        const confirmed = await confirm({
            title: `Викинути ${n} ${labelsWord(n)}?`,
            // Four sentences, in the order a person needs them: what these are,
            // what stops working, the one case where binning is the wrong move,
            // and who undoes it. No typed word — the bin is not a delete, and
            // «ConfirmDialog» reserves that box for what nothing can take back.
            message:
                `Це ваші етикетки за ${formatFullDate(day)}, які ніхто не відсканував на ` +
                'столі збирання. Після цього їхні номери не прийме жоден стіл. Якщо ' +
                'етикетка вже на пакеті - спершу відскануйте пакет на столі збирання. ' +
                'Повернути номер може бригадир у панелі.',
            confirmLabel: `Викинути ${n} ${labelsWord(n)}`,
            danger: true,
        });
        if (confirmed) discard.mutate(chosen);
    };

    return (
        <section className="flex flex-col gap-4" aria-label="Етикетки виробів">
            <div className="flex flex-col gap-1">
                <h2 className="overline text-ink-muted">Етикетки виробів</h2>
                <p className="text-xs text-ink-muted">
                    Скільки етикеток ви надрукували цього дня і що з ними сталося.
                </p>
            </div>

            {/* The day is already pinned by «Дані за день» above, so the headline
                figure names the fact and not the date. */}
            <StatCard label="Надруковано" value={labels.printed} />

            <Card padding="md" className="flex flex-col gap-3">
                <ul className="flex flex-col divide-y divide-line">
                    {slices.map(({ key, label, value }) => (
                        <li key={key} className="flex items-center justify-between gap-4 py-2">
                            <span className="min-w-0 break-words text-sm text-ink">{label}</span>
                            <span className="shrink-0 text-sm font-semibold tnum text-ink">
                                {value}
                            </span>
                        </li>
                    ))}
                </ul>

                {swept !== null && (
                    <p className="text-sm text-success" role="status">
                        {`Викинуто ${swept.discarded ?? swept.serials.length} ${labelsWord(
                            swept.discarded ?? swept.serials.length,
                        )}.`}
                    </p>
                )}

                {labels.unused > 0 && !picking && (
                    <Button variant="secondary" size="sm" onClick={openPicker}>
                        Вибрати, що викинути
                    </Button>
                )}

                {picking && (
                    <div className="flex flex-col gap-3">
                        <p className="text-sm text-ink-muted">
                            {`Обрано ${chosen.length} з ${labels.unused_serials.length}`}
                        </p>

                        <div className="max-h-72 overflow-y-auto rounded-md border border-line p-2">
                            {labels.unused_serials.map((serial) => (
                                <label
                                    key={serial}
                                    className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-surface-raised"
                                >
                                    <input
                                        type="checkbox"
                                        className="accent-accent"
                                        checked={ticked.has(serial)}
                                        onChange={() => toggle(serial)}
                                    />
                                    <span className="tnum text-ink">{serialForPeople(serial)}</span>
                                </label>
                            ))}
                        </div>

                        <Button
                            variant="ghost"
                            size="sm"
                            onClick={() =>
                                setTicked(
                                    chosen.length === labels.unused_serials.length
                                        ? new Set()
                                        : new Set(labels.unused_serials),
                                )
                            }
                        >
                            {chosen.length === labels.unused_serials.length
                                ? 'Зняти всі'
                                : 'Позначити всі'}
                        </Button>

                        <div className="flex flex-wrap gap-2">
                            <Button
                                variant="danger"
                                size="sm"
                                disabled={chosen.length === 0}
                                isLoading={discard.isPending}
                                onClick={() => void askAndDiscard()}
                            >
                                {`Викинути ${chosen.length} ${labelsWord(chosen.length)}`}
                            </Button>
                            <Button variant="ghost" size="sm" onClick={closePicker}>
                                Скасувати
                            </Button>
                        </div>
                    </div>
                )}

                {discard.isError && (
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {stationErrorText(discard.error)}
                    </p>
                )}
            </Card>

            {byBattery.length > 0 && (
                <Card padding="md" className="flex flex-col gap-2">
                    <span className="overline">Надруковано за моделями</span>
                    <ul className="flex flex-col divide-y divide-line">
                        {byBattery.map((row) => (
                            <li
                                key={row.battery_id}
                                className="flex items-center justify-between gap-4 py-2"
                            >
                                <span className="min-w-0 break-words text-sm text-ink">
                                    {row.battery_name}
                                </span>
                                <span className="shrink-0 text-sm font-semibold tnum text-ink">
                                    {`${row.count} шт.`}
                                </span>
                            </li>
                        ))}
                    </ul>
                </Card>
            )}
        </section>
    );
}
