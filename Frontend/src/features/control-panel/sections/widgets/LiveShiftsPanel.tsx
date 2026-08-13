import { useEffect, useRef, useState } from 'react';
import { Eye } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Button, Card, CardHeader } from '@/components/ui';
import { shortenName } from '../director.utils';
import type { ShiftLiveStatus } from '@/api/director.api';

/* Entrance stagger runs 200 ms delay (item 8) + 200 ms animation; the guard
   flips after both so removing .stagger-item is visually inert. */
const ENTRANCE_MS = 500;
/* Row flash is 600 ms; clear the attribute just after so a later change can
   retrigger the animation by re-adding it. */
const FLASH_CLEAR_MS = 700;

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

    // First-mount gate for the entrance stagger. The flip must be async (the
    // compiler lint rejects a bare setState in an effect body) and must land
    // after the animation has finished, or removing the class cancels it.
    const [entrance, setEntrance] = useState(true);
    useEffect(() => {
        const timer = setTimeout(() => setEntrance(false), ENTRANCE_MS);
        return () => clearTimeout(timer);
    }, []);

    // submitted_at is the row's own change marker; remember the previous value
    // and flash the rows where it moved. The comparison lives in the effect —
    // reading the ref during render is a Rules of React violation here.
    const prevStampsRef = useRef<Record<number, string>>({});
    const [flashedIds, setFlashedIds] = useState<ReadonlySet<number>>(() => new Set());
    useEffect(() => {
        const prev = prevStampsRef.current;
        const next: Record<number, string> = {};
        const changed = new Set<number>();
        for (const shift of visibleLiveShifts) {
            next[shift.foreman_id] = shift.submitted_at;
            const before = prev[shift.foreman_id];
            if (before !== undefined && before !== shift.submitted_at) {
                changed.add(shift.foreman_id);
            }
        }
        prevStampsRef.current = next;
        if (changed.size === 0) return;
        const raf = requestAnimationFrame(() => setFlashedIds(changed));
        const timer = setTimeout(
            () => setFlashedIds((current) => (current.size === 0 ? current : new Set())),
            FLASH_CLEAR_MS,
        );
        return () => {
            cancelAnimationFrame(raf);
            clearTimeout(timer);
        };
    }, [visibleLiveShifts]);

    return (
        <Card padding="md" className="flex max-h-[450px] min-w-0 flex-col">
            <CardHeader title="Статуси бригадирів" />
            <div className="scrollbar-hide flex flex-col gap-2 overflow-y-auto pr-1">
                {visibleLiveShifts.map((shift, index) => (
                    // The inline delay leaves with the stagger class: kept
                    // around, it would postpone the row-flash animation too.
                    <div
                        key={shift.foreman_id}
                        data-flash={flashedIds.has(shift.foreman_id) || undefined}
                        className={`${entrance ? 'stagger-item ' : ''}flex min-h-[56px] items-center justify-between gap-3 rounded-md border border-line bg-canvas px-4 py-2`}
                        style={entrance ? { animationDelay: `${Math.min(index, 8) * 25}ms` } : undefined}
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
