import type { TableRefusals } from '@/api/refusals.schema';
import { REFUSALS_UNAVAILABLE, refusalLine } from '@/features/production/refusals';

interface Table {
    label: string;
    refusals: TableRefusals | null | undefined;
}

/**
 * Today's refused scans under a PC or a tablet («СК-2», 05.10.2026) — one line
 * per table its screen shows. A quiet table draws nothing: a «0» under every
 * row would hide the one that matters. The table is named only when the device
 * shows more than one, and Redis that cannot answer is said once, not per table.
 */
export default function RefusalLines({ tables }: { tables: Table[] }) {
    const lines = tables.flatMap((table) => {
        const line = refusalLine(table.refusals);
        return line && !line.unavailable ? [{ label: table.label, text: line.text }] : [];
    });
    const down = tables.some((table) => refusalLine(table.refusals)?.unavailable);
    if (lines.length === 0 && !down) return null;

    const named = tables.length > 1;
    return (
        <ul
            aria-label="Відмови сканування сьогодні"
            className="m-0 flex list-none flex-col gap-0.5 p-0"
        >
            {lines.map((line) => (
                <li key={line.label} className="text-sm font-semibold text-warning">
                    {named ? `«${line.label}»: ${line.text}` : line.text}
                </li>
            ))}
            {down && <li className="text-sm text-ink-muted">{REFUSALS_UNAVAILABLE}</li>}
        </ul>
    );
}
