import { Eye } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Button, Card, CardHeader } from '@/components/ui';
import { shortenName } from '../director.utils';
import type { ShiftLiveStatus } from '@/api/director.api';

/** Status chip = dot + label; the dot carries the status token color. */
function StatusChip({ status }: { status: ShiftLiveStatus['status'] }) {
    if (status === 'closed' || status === 'exported') {
        return (
            <span className="flex items-center gap-1.5 text-xs font-semibold text-success">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-success" />
                Збережено
            </span>
        );
    }
    if (status === 'draft') {
        return (
            <span className="flex items-center gap-1.5 text-xs font-semibold text-accent-text">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent" />
                Відкрито
            </span>
        );
    }
    return (
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Не починав
        </span>
    );
}

export default function LiveShiftsPanel({
    visibleLiveShifts,
}: {
    visibleLiveShifts: ShiftLiveStatus[];
}) {
    const navigate = useNavigate();

    return (
        <Card padding="md" className="flex max-h-[450px] min-w-0 flex-col">
            <CardHeader title="Статуси бригадирів" />
            <div className="scrollbar-hide flex flex-col gap-2 overflow-y-auto pr-1">
                {visibleLiveShifts.map((shift) => (
                    <div
                        key={shift.foreman_id}
                        className="flex min-h-[56px] items-center justify-between gap-3 rounded-md border border-line bg-canvas px-4 py-2"
                    >
                        <div className="flex min-w-0 flex-col">
                            <span className="truncate text-sm font-semibold text-ink">
                                {shortenName(shift.foreman_name)}
                            </span>
                            <span className="text-xs text-ink-subtle">
                                {shift.submitted_at !== '-'
                                    ? `Оновлено: ${shift.submitted_at}`
                                    : 'Оновлень немає'}
                            </span>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                            <StatusChip status={shift.status} />
                            {shift.shift_id && shift.status !== 'not_started' && (
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label="Переглянути звіт"
                                    onClick={() =>
                                        void navigate(`/read-only-shift/${shift.shift_id}`)
                                    }
                                >
                                    <Eye size={20} aria-hidden="true" />
                                </Button>
                            )}
                        </div>
                    </div>
                ))}
            </div>
        </Card>
    );
}
