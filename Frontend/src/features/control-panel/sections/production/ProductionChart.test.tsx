import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { axisTick, type ChartSpec } from './chartSeries';
import ProductionChart from './ProductionChart';

// recharts draws nothing in jsdom (no layout, so every size is 0); what these
// tests are about is what the chart is told, so each part records its props.
const seen = vi.hoisted(() => ({
    reference: [] as Record<string, unknown>[],
    yAxis: [] as Record<string, unknown>[],
}));

vi.mock('recharts', () => {
    const Box = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
    const Nothing = () => null;
    return {
        ResponsiveContainer: Box,
        LineChart: Box,
        BarChart: Box,
        CartesianGrid: Nothing,
        Legend: Nothing,
        Tooltip: Nothing,
        XAxis: Nothing,
        Line: Nothing,
        Bar: Nothing,
        YAxis: (props: Record<string, unknown>) => {
            seen.yAxis.push(props);
            return null;
        },
        ReferenceLine: (props: Record<string, unknown>) => {
            seen.reference.push(props);
            return null;
        },
    };
});

const NORM: ChartSpec = {
    kind: 'bars',
    unit: 'percent',
    label: 'Норма по днях',
    reference: 100,
    series: [{ key: 'p', label: 'Норма', color: 'var(--p-chart-1)' }],
    rows: [{ x: '01.10', p: 64 }],
};

const TEMPO: ChartSpec = {
    kind: 'lines',
    unit: 'minutes',
    label: 'Темп',
    series: [{ key: 't', label: 'ПА-48', color: 'var(--p-chart-1)' }],
    rows: [{ x: 'з 06.10', t: 0.0012 }],
};

beforeEach(() => {
    seen.reference.length = 0;
    seen.yAxis.length = 0;
});

describe('ProductionChart («КЯ-10»)', () => {
    it('draws the 100 % line even when every day is under it', () => {
        render(<ProductionChart spec={NORM} />);

        expect(seen.reference).toHaveLength(1);
        expect(seen.reference[0]).toMatchObject({ y: 100, ifOverflow: 'extendDomain' });
    });

    it('prints the tempo axis with a decimal comma', () => {
        render(<ProductionChart spec={TEMPO} />);

        const format = seen.yAxis[0]?.tickFormatter as (value: unknown) => string;
        expect(format(0.0012)).toBe('0,0012');
        expect(format(4)).toBe('4');
    });
});

describe('axisTick', () => {
    it('says a percent with its sign and any other number in Ukrainian', () => {
        expect(axisTick(84, 'percent')).toBe('84 %');
        expect(axisTick(2.5, 'minutes')).toBe('2,5');
        expect(axisTick(12, 'count')).toBe('12');
        expect(axisTick('01.10', 'count')).toBe('01.10');
    });
});
