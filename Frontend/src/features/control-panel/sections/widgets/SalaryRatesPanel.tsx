import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Wallet } from 'lucide-react';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';
import { PER_HOUR, ratePair } from '@/lib/money';

/**
 * The two hourly rates, edited behind an explicit save/cancel pair.
 *
 * It sat on «Огляд» until 28.08.2026 and now sits on «Оплати», directly under
 * the StatCard that reports the rates the LAST payroll run used. Those two are
 * different answers and will disagree for as long as nobody runs the report,
 * so the subtitle here says which one this is.
 *
 * The numbers are the server's since batch «Д6». They used to be
 * `usePersistentState('director_rate_high')` — one copy per browser, so the
 * office computer and the laptop held different prices, clearing the browser
 * silently reset both to 180/150, and the owner's question of 29.08.2026,
 * «почему сейчас нельзя добавить ставку зарплаты», had the uncomfortable
 * answer that you could, and it went nowhere anybody else could see.
 */
export default function SalaryRatesPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(0);
    const [tempRateLow, setTempRateLow] = useState(0);

    const { data, isLoading } = useQuery({
        queryKey: directorKeys.payrollRates(),
        queryFn: directorApi.getPayrollRates,
    });
    const rateHigh = data?.rate_high ?? 0;
    const rateLow = data?.rate_low ?? 0;

    const save = useMutation({
        mutationFn: () => directorApi.savePayrollRates(tempRateHigh, tempRateLow),
        onSuccess: (result) => {
            // Invariant 29: the editor closes because the server wrote it, and
            // the numbers on screen come back from the query rather than from
            // what was typed.
            setEditRates(false);
            void queryClient.invalidateQueries({ queryKey: directorKeys.payrollRates() });
            toast.success(
                result.changed
                    ? `Ставки: ${ratePair(result.rate_high, result.rate_low)}`
                    : 'Ставки не змінилися',
            );
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти ставки', 6000),
    });

    // Seeded on ENTERING the editor, not once at mount. The drafts used to be
    // initialised on the first render and only «Скасувати» reseeded them, so
    // reopening the editor after the rates had changed elsewhere showed the
    // stale pair — and saving wrote those old numbers straight back.
    const startEditing = () => {
        setTempRateHigh(rateHigh);
        setTempRateLow(rateLow);
        setEditRates(true);
    };

    // The CHECK behind these refuses zero and negatives, and a refusal after
    // the fact is a worse way to learn it than a disabled button.
    const usable = tempRateHigh > 0 && tempRateLow > 0;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" />
                        Ставки зарплати
                    </span>
                }
                subtitle="Спільні для всієї контори; застосуються під час наступного розрахунку ЗП"
                action={
                    !editRates ? (
                        <Button
                            variant="secondary"
                            size="sm"
                            onClick={startEditing}
                            disabled={isLoading}
                        >
                            Змінити
                        </Button>
                    ) : (
                        // CardHeader already lays the action out as a wrapping
                        // flex row, so the pair needs no wrapper of its own.
                        <>
                            <Button
                                variant="success"
                                size="sm"
                                disabled={!usable}
                                isLoading={save.isPending}
                                onClick={() => save.mutate()}
                            >
                                Зберегти
                            </Button>
                            <Button
                                variant="danger"
                                size="sm"
                                onClick={() => {
                                    setEditRates(false);
                                    setTempRateHigh(rateHigh);
                                    setTempRateLow(rateLow);
                                }}
                            >
                                Скасувати
                            </Button>
                        </>
                    )
                }
            />
            {isLoading ? (
                <Skeleton lines={2} className="h-20" />
            ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                    {/* min-w-0 on the label, shrink-0 on the figure: the rate is
                    the number, and it must not be what gives way when the two
                    share a phone's width. */}
                    <div className="bg-surface-raised/40 p-4 sm:p-6 rounded-lg border border-accent/50 flex justify-between items-center gap-3 shadow-inner">
                        <div className="min-w-0 text-accent-text font-semibold text-sm">
                            Висока ставка{' '}
                            <span className="block text-ink-muted text-xs mt-1.5">
                                (Паяння/Зварювання)
                            </span>
                        </div>
                        <div className="flex shrink-0 items-end gap-2">
                            {editRates ? (
                                <Input
                                    type="number"
                                    aria-label={`Висока ставка, ${PER_HOUR}`}
                                    className="w-24 border-accent bg-canvas py-2 text-center text-3xl font-semibold"
                                    value={tempRateHigh}
                                    onChange={(e) => setTempRateHigh(Number(e.target.value))}
                                />
                            ) : (
                                <span className="text-4xl font-semibold text-ink leading-none">
                                    {rateHigh}
                                </span>
                            )}
                            <span className="whitespace-nowrap text-ink-muted font-semibold text-sm pb-1">
                                {PER_HOUR}
                            </span>
                        </div>
                    </div>
                    <div className="bg-surface-raised/40 p-4 sm:p-6 rounded-lg border border-info/50 flex justify-between items-center gap-3 shadow-inner">
                        <div className="min-w-0 text-info font-semibold text-sm">
                            Низька ставка{' '}
                            <span className="block text-ink-muted text-xs mt-1.5">(Інші)</span>
                        </div>
                        <div className="flex shrink-0 items-end gap-2">
                            {editRates ? (
                                <Input
                                    type="number"
                                    aria-label={`Низька ставка, ${PER_HOUR}`}
                                    className="w-24 border-info bg-canvas py-2 text-center text-3xl font-semibold"
                                    value={tempRateLow}
                                    onChange={(e) => setTempRateLow(Number(e.target.value))}
                                />
                            ) : (
                                <span className="text-4xl font-semibold text-ink leading-none">
                                    {rateLow}
                                </span>
                            )}
                            <span className="whitespace-nowrap text-ink-muted font-semibold text-sm pb-1">
                                {PER_HOUR}
                            </span>
                        </div>
                    </div>
                </div>
            )}
        </Card>
    );
}
