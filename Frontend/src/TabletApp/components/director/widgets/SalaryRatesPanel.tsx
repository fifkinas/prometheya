import { useState } from 'react';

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
        <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
            <div className="flex flex-col md:flex-row justify-between items-start md:items-center mb-6 pb-4 border-b border-surface-raised gap-4">
                <h2 className="text-xl font-black text-ink uppercase tracking-widest m-0">
                    💰 Ставки Зарплати
                </h2>
                {!editRates ? (
                    <button
                        className="bg-surface-raised hover:bg-line-strong text-ink text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors shadow-sm"
                        onClick={() => setEditRates(true)}
                    >
                        Змінити
                    </button>
                ) : (
                    <div className="flex gap-3">
                        <button
                            className="bg-success hover:opacity-90 text-on-accent text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors shadow-md"
                            onClick={() => {
                                setRateHigh(tempRateHigh);
                                setRateLow(tempRateLow);
                                setEditRates(false);
                            }}
                        >
                            Зберегти
                        </button>
                        <button
                            className="bg-danger/15 hover:bg-danger/15 border border-danger/30 text-danger text-[13px] font-black uppercase tracking-widest px-6 py-3 rounded-xl transition-colors"
                            onClick={() => {
                                setEditRates(false);
                                setTempRateHigh(rateHigh);
                                setTempRateLow(rateLow);
                            }}
                        >
                            Скасувати
                        </button>
                    </div>
                )}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                <div className="bg-surface-raised/40 p-6 rounded-[24px] border border-accent/50 flex justify-between items-center shadow-inner">
                    <div className="text-accent-text font-black text-[14px] uppercase tracking-widest">
                        Висока ставка{' '}
                        <span className="block text-ink-muted text-[11px] mt-1.5">
                            (Пайка/Сварка)
                        </span>
                    </div>
                    <div className="flex items-end gap-2">
                        {editRates ? (
                            <input
                                type="number"
                                className="w-24 text-3xl bg-canvas text-ink border border-accent rounded-xl text-center py-2 outline-none font-black shadow-inner"
                                value={tempRateHigh}
                                onChange={(e) => setTempRateHigh(Number(e.target.value))}
                            />
                        ) : (
                            <span className="text-4xl font-black text-ink leading-none">
                                {rateHigh}
                            </span>
                        )}
                        <span className="text-ink-muted font-bold text-[15px] pb-1">грн/год</span>
                    </div>
                </div>
                <div className="bg-surface-raised/40 p-6 rounded-[24px] border border-info/50 flex justify-between items-center shadow-inner">
                    <div className="text-info font-black text-[14px] uppercase tracking-widest">
                        Низька ставка{' '}
                        <span className="block text-ink-muted text-[11px] mt-1.5">(Інші)</span>
                    </div>
                    <div className="flex items-end gap-2">
                        {editRates ? (
                            <input
                                type="number"
                                className="w-24 text-3xl bg-canvas text-ink border border-info rounded-xl text-center py-2 outline-none font-black shadow-inner"
                                value={tempRateLow}
                                onChange={(e) => setTempRateLow(Number(e.target.value))}
                            />
                        ) : (
                            <span className="text-4xl font-black text-ink leading-none">
                                {rateLow}
                            </span>
                        )}
                        <span className="text-ink-muted font-bold text-[15px] pb-1">грн/год</span>
                    </div>
                </div>
            </div>
        </div>
    );
}
