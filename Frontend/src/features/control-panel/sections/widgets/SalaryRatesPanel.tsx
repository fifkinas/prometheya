import { useState } from 'react';
import { Wallet } from 'lucide-react';

import { Card, CardHeader } from '@/components/ui';

interface SalaryRatesPanelProps {
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

/** The two hourly rates, edited behind an explicit save/cancel pair. */
export default function SalaryRatesPanel({
    rateHigh,
    setRateHigh,
    rateLow,
    setRateLow,
}: SalaryRatesPanelProps) {
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" />
                        Ставки зарплати
                    </span>
                }
                action={
                    !editRates ? (
                        <button
                            className="bg-surface-raised hover:bg-line-strong text-ink text-sm font-semibold px-6 py-3 rounded-md transition-colors"
                            onClick={() => setEditRates(true)}
                        >
                            Змінити
                        </button>
                    ) : (
                        <div className="flex gap-3">
                            <button
                                className="bg-success hover:opacity-90 text-on-accent text-sm font-semibold px-6 py-3 rounded-md transition-colors"
                                onClick={() => {
                                    setRateHigh(tempRateHigh);
                                    setRateLow(tempRateLow);
                                    setEditRates(false);
                                }}
                            >
                                Зберегти
                            </button>
                            <button
                                className="bg-danger/15 hover:bg-danger/15 border border-danger/30 text-danger text-sm font-semibold px-6 py-3 rounded-md transition-colors"
                                onClick={() => {
                                    setEditRates(false);
                                    setTempRateHigh(rateHigh);
                                    setTempRateLow(rateLow);
                                }}
                            >
                                Скасувати
                            </button>
                        </div>
                    )
                }
            />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                <div className="bg-surface-raised/40 p-6 rounded-lg border border-accent/50 flex justify-between items-center shadow-inner">
                    <div className="text-accent-text font-semibold text-sm">
                        Висока ставка{' '}
                        <span className="block text-ink-muted text-xs mt-1.5">
                            (Паяння/Зварювання)
                        </span>
                    </div>
                    <div className="flex items-end gap-2">
                        {editRates ? (
                            <input
                                type="number"
                                className="w-24 text-3xl bg-canvas text-ink border border-accent rounded-md text-center py-2 outline-none font-semibold shadow-inner"
                                value={tempRateHigh}
                                onChange={(e) => setTempRateHigh(Number(e.target.value))}
                            />
                        ) : (
                            <span className="text-4xl font-semibold text-ink leading-none">
                                {rateHigh}
                            </span>
                        )}
                        <span className="text-ink-muted font-semibold text-sm pb-1">грн/год</span>
                    </div>
                </div>
                <div className="bg-surface-raised/40 p-6 rounded-lg border border-info/50 flex justify-between items-center shadow-inner">
                    <div className="text-info font-semibold text-sm">
                        Низька ставка{' '}
                        <span className="block text-ink-muted text-xs mt-1.5">(Інші)</span>
                    </div>
                    <div className="flex items-end gap-2">
                        {editRates ? (
                            <input
                                type="number"
                                className="w-24 text-3xl bg-canvas text-ink border border-info rounded-md text-center py-2 outline-none font-semibold shadow-inner"
                                value={tempRateLow}
                                onChange={(e) => setTempRateLow(Number(e.target.value))}
                            />
                        ) : (
                            <span className="text-4xl font-semibold text-ink leading-none">
                                {rateLow}
                            </span>
                        )}
                        <span className="text-ink-muted font-semibold text-sm pb-1">грн/год</span>
                    </div>
                </div>
            </div>
        </Card>
    );
}
