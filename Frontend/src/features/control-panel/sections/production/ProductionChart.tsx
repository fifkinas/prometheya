import {
    Bar,
    BarChart,
    CartesianGrid,
    Legend,
    Line,
    LineChart,
    ReferenceLine,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from 'recharts';

import { axisTick, REFERENCE_OVERFLOW, valueText, type ChartSpec } from './chartSeries';

// Read once at module load: the animation is recharts' own JavaScript, which
// the global CSS reduced-motion switch cannot reach («PhasesChart» does the same).
const REDUCED_MOTION =
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const AXIS = {
    stroke: 'var(--p-ink-muted)',
    fontSize: 12,
    tickLine: false,
    axisLine: false,
} as const;

const TOOLTIP = {
    contentStyle: {
        backgroundColor: 'var(--p-surface)',
        borderColor: 'var(--p-line-strong)',
        borderRadius: '8px',
        color: 'var(--p-ink)',
        fontSize: '13px',
    },
    // The values wear ink, not the series colour: the swatch beside them names the series.
    itemStyle: { color: 'var(--p-ink)' },
    labelStyle: { color: 'var(--p-ink-muted)', fontWeight: 600 },
    cursor: { fill: 'var(--p-surface-hover)' },
} as const;

/** Wide enough for every day to keep a readable bar; a phone scrolls inside the card. */
function minWidth(spec: ChartSpec): number {
    if (spec.horizontal) return 320;
    return Math.max(320, spec.rows.length * (spec.kind === 'bars' ? 22 : 28) + 80);
}

/** Tall enough for a bar per category when they run down the side. */
function height(spec: ChartSpec): number {
    if (!spec.horizontal) return 260;
    return Math.max(140, spec.rows.length * 30 + 60);
}

function legendText(value: string) {
    return <span style={{ color: 'var(--p-ink-muted)', fontSize: 12 }}>{value}</span>;
}

/**
 * Every chart of «Графіки» and the person's card («КЯ-6»). Split out so
 * recharts loads in its own chunk, only when a chart is on screen; the caller
 * puts it inside a box of the same height behind `React.lazy`.
 *
 * Marks follow one set of rules: bars at most 24 px with a 4 px rounded end
 * on the value side, lines 2 px with a ringed 4 px dot, a solid hairline grid,
 * one axis, a legend once there are two series, colours from the
 * `--p-chart-*` tokens, and a stage series from its `--p-stage-*` token («ЗВ-2a»).
 */
export default function ProductionChart({ spec }: { spec: ChartSpec }) {
    const format = (value: unknown) =>
        typeof value === 'number'
            ? valueText(value, spec.unit)
            : typeof value === 'string'
              ? value
              : '—';
    const tick = (value: unknown) => axisTick(value, spec.unit);
    const legend = spec.series.length >= 2;
    const reference =
        spec.reference === undefined ? null : (
            <ReferenceLine
                {...(spec.horizontal ? { x: spec.reference } : { y: spec.reference })}
                ifOverflow={REFERENCE_OVERFLOW}
                stroke="var(--p-ink-muted)"
                strokeWidth={1}
                label={{
                    value: `${spec.reference} %`,
                    position: spec.horizontal ? 'top' : 'right',
                    fill: 'var(--p-ink-muted)',
                    fontSize: 12,
                }}
            />
        );

    return (
        <div className="overflow-x-auto" role="img" aria-label={spec.label}>
            <div style={{ minWidth: minWidth(spec), height: height(spec) }}>
                <ResponsiveContainer width="100%" height="100%">
                    {spec.kind === 'lines' ? (
                        <LineChart
                            data={spec.rows}
                            margin={{ top: 8, right: 40, bottom: 0, left: 0 }}
                        >
                            <CartesianGrid stroke="var(--p-line)" vertical={false} />
                            <XAxis dataKey="x" {...AXIS} />
                            <YAxis {...AXIS} width={52} tickFormatter={tick} />
                            <Tooltip {...TOOLTIP} formatter={format} />
                            {legend && <Legend formatter={legendText} />}
                            {reference}
                            {spec.series.map((series) => (
                                <Line
                                    key={series.key}
                                    dataKey={series.key}
                                    name={series.label}
                                    stroke={series.color}
                                    strokeWidth={2}
                                    dot={{
                                        r: 4,
                                        fill: series.color,
                                        stroke: 'var(--p-surface)',
                                        strokeWidth: 2,
                                    }}
                                    activeDot={{ r: 5, stroke: 'var(--p-surface)', strokeWidth: 2 }}
                                    connectNulls={false}
                                    isAnimationActive={!REDUCED_MOTION}
                                />
                            ))}
                        </LineChart>
                    ) : (
                        <BarChart
                            data={spec.rows}
                            layout={spec.horizontal ? 'vertical' : 'horizontal'}
                            margin={{ top: 8, right: 40, bottom: 0, left: 0 }}
                        >
                            <CartesianGrid
                                stroke="var(--p-line)"
                                vertical={!!spec.horizontal}
                                horizontal={!spec.horizontal}
                            />
                            {spec.horizontal ? (
                                <>
                                    <XAxis
                                        type="number"
                                        {...AXIS}
                                        tickFormatter={tick}
                                        allowDecimals={false}
                                    />
                                    <YAxis type="category" dataKey="x" {...AXIS} width={150} />
                                </>
                            ) : (
                                <>
                                    <XAxis dataKey="x" {...AXIS} />
                                    <YAxis
                                        {...AXIS}
                                        width={52}
                                        tickFormatter={tick}
                                        allowDecimals={false}
                                    />
                                </>
                            )}
                            <Tooltip {...TOOLTIP} formatter={format} />
                            {legend && <Legend formatter={legendText} />}
                            {reference}
                            {spec.series.map((series, i) => {
                                // Only the segment at the end of a stack is rounded:
                                // the rounding marks where the value ends, not each part.
                                const last = !spec.stacked || i === spec.series.length - 1;
                                const radius: [number, number, number, number] = !last
                                    ? [0, 0, 0, 0]
                                    : spec.horizontal
                                      ? [0, 4, 4, 0]
                                      : [4, 4, 0, 0];
                                return (
                                    <Bar
                                        key={series.key}
                                        dataKey={series.key}
                                        name={series.label}
                                        fill={series.color}
                                        radius={radius}
                                        maxBarSize={24}
                                        {...(spec.stacked
                                            ? {
                                                  stackId: 'stack',
                                                  stroke: 'var(--p-surface)',
                                                  strokeWidth: 2,
                                              }
                                            : {})}
                                        isAnimationActive={!REDUCED_MOTION}
                                    />
                                );
                            })}
                        </BarChart>
                    )}
                </ResponsiveContainer>
            </div>
        </div>
    );
}
