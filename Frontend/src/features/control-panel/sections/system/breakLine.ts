import type { WorkBreak } from '@/api/door.api';

const short = (clock: string) => clock.slice(0, 5);

/** «10:20–10:25 · Перерва · щодня · віднімається» */
export const breakLine = (row: WorkBreak) =>
    [
        `${short(row.starts)}–${short(row.ends)}`,
        row.name,
        row.days_label,
        row.deducted ? 'віднімається' : 'не віднімається',
    ].join(' · ');
