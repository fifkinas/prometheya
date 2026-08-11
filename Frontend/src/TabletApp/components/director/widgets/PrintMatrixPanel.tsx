import { shortenName } from '@/TabletApp/components/director/director.utils';
import type { DashboardData } from '@/TabletApp/components/director/useDirectorData';

interface PrintMatrixPanelProps {
    analytics: DashboardData['analytics'];
}

/** Who printed labels today and for whom. */
export default function PrintMatrixPanel({ analytics }: PrintMatrixPanelProps) {
    return (
        <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg flex flex-col max-h-[450px]">
            <h2 className="text-lg font-black text-ink uppercase tracking-widest mb-6 pb-4 border-b border-surface-raised">
                🖨 Матриця Друку
            </h2>
            <div className="flex flex-col gap-4 overflow-y-auto pr-2 scrollbar-hide">
                {analytics?.print_matrix && analytics.print_matrix.length > 0 ? (
                    analytics.print_matrix.map((item) => (
                        <div
                            key={item.author}
                            className="bg-surface-raised/40 p-5 rounded-[24px] border border-line-strong"
                        >
                            <div className="flex justify-between items-center mb-4 pb-4 border-b border-line-strong/50">
                                <span className="font-black text-info uppercase tracking-widest text-[16px]">
                                    {shortenName(item.author)}
                                </span>
                                <span className="text-accent-text font-black text-xl">
                                    {item.total_by_author}{' '}
                                    <span className="text-[13px] text-ink-muted">шт.</span>
                                </span>
                            </div>
                            <div className="flex flex-col gap-2">
                                {item.printed_for.map((t) => (
                                    <div
                                        key={t.target}
                                        className="flex justify-between text-[14px] font-bold text-ink-muted pl-3 border-l-2 border-line-strong"
                                    >
                                        <span className="truncate pr-3">
                                            ↳ для {shortenName(t.target)}
                                        </span>
                                        <span className="text-ink font-black shrink-0">
                                            {t.amount}
                                        </span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    ))
                ) : (
                    <div className="text-center text-ink-subtle py-8 font-black uppercase tracking-widest">
                        Друків сьогодні не було
                    </div>
                )}
            </div>
        </div>
    );
}
