import { CornerDownRight, Printer } from 'lucide-react';

import { Card, CardHeader } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

interface PrintMatrixPanelProps {
    analytics: DashboardData['analytics'];
}

/** Who printed labels today and for whom. */
export default function PrintMatrixPanel({ analytics }: PrintMatrixPanelProps) {
    return (
        <Card padding="md" className="flex max-h-[450px] min-w-0 flex-col">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Printer size={16} aria-hidden="true" />
                        Матриця друку
                    </span>
                }
                subtitle={`Тих, хто друкував: ${analytics?.print_matrix?.length ?? 0}`}
            />
            {/* No scrollbar-hide: the card is capped at 450px, and a hidden
                scrollbar made a cut list look like a complete one. */}
            <div className="flex flex-col gap-4 overflow-y-auto pr-2">
                {analytics?.print_matrix && analytics.print_matrix.length > 0 ? (
                    analytics.print_matrix.map((item) => (
                        <div
                            key={item.author}
                            className="bg-surface-raised/40 p-5 rounded-lg border border-line-strong"
                        >
                            {/* The nested rows below already carry min-w-0 /
                                shrink-0; the header they sit under did not, so
                                it was the one line that squeezed. */}
                            <div className="flex justify-between items-center gap-3 mb-4 pb-4 border-b border-line-strong/50">
                                <span className="min-w-0 truncate font-semibold text-info text-base">
                                    {shortenName(item.author)}
                                </span>
                                <span className="shrink-0 whitespace-nowrap text-accent-text font-semibold text-xl">
                                    {item.total_by_author}{' '}
                                    <span className="text-sm text-ink-muted">шт.</span>
                                </span>
                            </div>
                            <div className="flex flex-col gap-2">
                                {item.printed_for.map((t) => (
                                    <div
                                        key={t.target}
                                        className="flex justify-between text-sm font-semibold text-ink-muted pl-3 border-l-2 border-line-strong"
                                    >
                                        <span className="inline-flex min-w-0 items-center gap-1.5 pr-3">
                                            <CornerDownRight
                                                size={14}
                                                aria-hidden="true"
                                                className="shrink-0"
                                            />
                                            <span className="truncate">
                                                для {shortenName(t.target)}
                                            </span>
                                        </span>
                                        <span className="text-ink font-semibold shrink-0">
                                            {t.amount}
                                        </span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    ))
                ) : (
                    <div className="text-center text-ink-subtle py-8 font-semibold">
                        Друків сьогодні не було
                    </div>
                )}
            </div>
        </Card>
    );
}
