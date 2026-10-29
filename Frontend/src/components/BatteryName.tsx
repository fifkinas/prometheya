import type { BatteryColor } from '@/lib/batteryColor';

interface BatteryNameProps {
    name: string;
    /** The server's `{bg, fg}` for this card; null or absent is neutral. */
    color?: BatteryColor | null | undefined;
    /**
     * `dot` — a swatch before the name, for a row in a list a person scans by
     * colour. `pill` — the name itself on the colour, for the one battery a
     * screen is about.
     */
    variant?: 'dot' | 'pill';
    /** The revision as the column holds it; shown as «рев. 02». */
    revision?: number | null | undefined;
    className?: string;
}

const revisionLabel = (revision: number) => `рев. ${String(revision).padStart(2, '0')}`;

/**
 * A battery's name in its colour («Ж-8») — the one component every picker uses.
 *
 * The colour is DATA, not style: a director picks it in «Батареї → Кольори»,
 * the server computes `{bg, fg}` and this paints it with an inline style. That
 * is the one exception to invariant 17 (semantic tokens only), and it is an
 * exception for a value that arrives at runtime — nothing here hardcodes a hex.
 *
 * A card with no colour keeps its place: the dot is drawn as an outline in the
 * line token and the pill on the neutral surface, so a list where some cards
 * are coloured and some are not does not shift its names sideways.
 */
export default function BatteryName({
    name,
    color = null,
    variant = 'dot',
    revision = null,
    className = '',
}: BatteryNameProps) {
    const rev =
        revision !== null && revision !== undefined ? (
            <span className="shrink-0 text-xs font-normal opacity-80">
                {revisionLabel(revision)}
            </span>
        ) : null;

    if (variant === 'pill') {
        return (
            <span
                data-testid="battery-pill"
                className={`inline-flex min-w-0 max-w-full items-baseline gap-1.5 rounded-md px-2 py-0.5 font-semibold ${
                    color ? '' : 'border border-line bg-surface-raised text-ink'
                } ${className}`}
                style={color ? { backgroundColor: color.bg, color: color.fg } : undefined}
            >
                <span className="truncate">{name}</span>
                {rev}
            </span>
        );
    }

    return (
        <span className={`inline-flex min-w-0 max-w-full items-center gap-2 ${className}`}>
            <span
                aria-hidden="true"
                data-testid="battery-dot"
                className={`inline-block h-3 w-3 shrink-0 rounded-full ${color ? '' : 'border border-line-strong'}`}
                style={color ? { backgroundColor: color.bg } : undefined}
            />
            <span className="truncate">{name}</span>
            {rev}
        </span>
    );
}
