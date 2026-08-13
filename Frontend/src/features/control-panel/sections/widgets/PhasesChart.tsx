import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';

export interface PhasePoint {
    name: string;
    Кількість: number;
}

// Computed once at module load, not in render: the bar animation is a
// JS-driven recharts feature, so it must honor reduced motion itself
// (the global CSS kill switch cannot reach it).
const REDUCED_MOTION =
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/**
 * Split out purely so recharts can be code-split away from the dashboard shell.
 *
 * recharts was 96 KiB of the director chunk's 113 KiB, and none of it is needed
 * to paint the metrics row or the worker cards -- but all of it had to parse
 * before any of them appeared, which is why /director had the slowest first
 * paint of the nine routes once the other eight had been split.
 *
 * The caller renders this inside a fixed-height box behind React.lazy, so the
 * chart arriving later cannot move anything.
 */
export default function PhasesChart({ data }: { data: PhasePoint[] }) {
    return (
        <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data}>
                {/* Recharts takes a colour value rather than Tailwind classes,
                    so this refers to the token layer's variables directly --
                    that way the chart repaints along with a theme change too. */}
                <CartesianGrid strokeDasharray="3 3" stroke="var(--p-line)" vertical={false} />
                <XAxis
                    dataKey="name"
                    stroke="var(--p-ink-muted)"
                    fontSize={13}
                    fontFamily="Inter"
                    tickLine={false}
                    axisLine={false}
                    dy={10}
                />
                <YAxis
                    stroke="var(--p-ink-muted)"
                    fontSize={13}
                    fontFamily="Inter"
                    tickLine={false}
                    axisLine={false}
                    dx={-10}
                />
                <Tooltip
                    contentStyle={{
                        backgroundColor: 'var(--p-surface)',
                        borderColor: 'var(--p-line-strong)',
                        borderRadius: '16px',
                        color: 'var(--p-ink)',
                        fontWeight: 'bold',
                    }}
                    itemStyle={{ color: 'var(--p-accent-text)', fontWeight: '900' }}
                    cursor={{ fill: 'var(--p-surface-hover)' }}
                />
                <Bar
                    dataKey="Кількість"
                    fill="var(--p-accent)"
                    radius={[6, 6, 0, 0]}
                    maxBarSize={70}
                    animationDuration={400}
                    isAnimationActive={!REDUCED_MOTION}
                />
            </BarChart>
        </ResponsiveContainer>
    );
}
