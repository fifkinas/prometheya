import { useState } from 'react';
import { Wallet } from 'lucide-react';

import { Button, Card, CardHeader, Input } from '@/components/ui';

interface SalaryRatesPanelProps {
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

/**
 * The two hourly rates, edited behind an explicit save/cancel pair.
 *
 * It sat on «Огляд» until 28.08.2026 and now sits on «Оплати», directly under
 * the StatCard that reports the rates the LAST payroll run used. Those two are
 * different answers and will disagree for as long as nobody runs the report,
 * so the subtitle here says which one this is.
 */
export default function SalaryRatesPanel({
    rateHigh,
    setRateHigh,
    rateLow,
    setRateLow,
}: SalaryRatesPanelProps) {
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    // Seeded on ENTERING the editor, not once at mount. The drafts used to be
    // initialised on the first render and only «Скасувати» reseeded them, so
    // reopening the editor after the rates had changed elsewhere showed the
    // stale pair — and saving wrote those old numbers straight back.
    const startEditing = () => {
        setTempRateHigh(rateHigh);
        setTempRateLow(rateLow);
        setEditRates(true);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" />
                        Ставки зарплати
                    </span>
                }
                subtitle="Застосуються під час наступного розрахунку ЗП"
                action={
                    !editRates ? (
                        <Button variant="secondary" size="sm" onClick={startEditing}>
                            Змінити
                        </Button>
                    ) : (
                        // CardHeader already lays the action out as a wrapping
                        // flex row, so the pair needs no wrapper of its own.
                        <>
                            <Button
                                variant="success"
                                size="sm"
                                onClick={() => {
                                    setRateHigh(tempRateHigh);
                                    setRateLow(tempRateLow);
                                    setEditRates(false);
                                }}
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
                                aria-label="Висока ставка, грн/год"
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
                            грн/год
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
                                aria-label="Низька ставка, грн/год"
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
                            грн/год
                        </span>
                    </div>
                </div>
            </div>
        </Card>
    );
}
