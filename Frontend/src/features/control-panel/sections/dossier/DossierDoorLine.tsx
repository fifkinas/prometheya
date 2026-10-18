import { useQuery } from '@tanstack/react-query';
import { DoorOpen } from 'lucide-react';

import { doorApi } from '@/api/door.api';
import { doorKeys } from '@/api/queryKeys';
import { doorLine } from '@/features/control-panel/sections/door/doorLine';
import { todayKyivISO } from '@/lib/date';

/**
 * «Прохідна: …» in the dossier («ХК-6»): the door's figure for the day the
 * dossier is about, beside the foremen's marks and never merged into them
 * (decision D6 — the mark is what is paid).
 *
 * The door is read under `view_all_logs`; a viewer without it gets a 403 and
 * the line is simply not drawn, as it is while the read is in flight: a wrong
 * «подій немає» would say the person never came.
 */
export default function DossierDoorLine({ workerId, day }: { workerId: number; day: string }) {
    const { data, isSuccess } = useQuery({
        queryKey: doorKeys.workerDays(workerId, day, day),
        queryFn: () => doorApi.getWorkerDays(workerId, day, day),
        refetchInterval: day === todayKyivISO() ? 60_000 : false,
        retry: false,
    });
    if (!isSuccess) return null;
    const presence = data.find((row) => row.day === day) ?? null;
    return (
        <p className="mb-3 flex items-center gap-2 text-sm text-ink-muted tabular-nums">
            <DoorOpen size={14} aria-hidden="true" className="shrink-0" />
            <span>
                <span className="font-semibold text-ink">Прохідна: </span>
                {doorLine(presence)}
            </span>
        </p>
    );
}
