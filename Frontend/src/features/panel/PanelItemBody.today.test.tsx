import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import PanelItemBody, { type PanelItemContext } from './PanelItemBody';

/**
 * «Огляд › Сьогодні» is today whatever day the panel shows («Р-27m», review
 * 17.11.2026): on a chosen day it reads today's dashboard of its own, so
 * «Люди сьогодні» never counts the chosen day's marks.
 */

const reads = vi.hoisted(() => ({ days: [] as string[] }));

const dashboardFor = (day: string) =>
    ({
        liveShifts: [],
        analytics: null,
        liveAttendance: [{ worker_id: day === '2026-11-17' ? 17 : 16 }],
        workers: [],
        phasesData: [],
        materials: [],
        specs: [],
    }) as unknown as DashboardData;

vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: (_code: string | null, day: string) => {
        reads.days.push(day);
        return {
            data: dashboardFor(day),
            isLoading: false,
            isLive: true,
            refetch: vi.fn(),
        };
    },
}));

vi.mock('@/features/control-panel/sections/widgets/MainTab.tsx', () => ({
    default: ({ data, view }: { data: DashboardData; view: string }) => (
        <p>
            {view}: marks of {String(data.liveAttendance[0]?.worker_id)}
        </p>
    ),
}));

vi.mock('@/features/people/usePersonOpener', () => ({ usePersonOpener: () => vi.fn() }));

function ctxOn(attDate: string): PanelItemContext {
    return {
        workerId: '9001',
        fullName: 'Гордієнко Олена Петрівна',
        printRole: null,
        role: 'super_admin',
        rank: 6,
        permissions: ['access_control_panel', 'view_all_logs'],
        printFor: [],
        guards: null,
        mayEndTrial: false,
        askedAboutTrials: false,
        dashboard: {
            // The panel's own read: the chosen day's.
            data: dashboardFor(attDate),
            isLoading: false,
            isLive: true,
            reload: vi.fn(),
        },
        attDate,
        setAttDate: vi.fn(),
        showDrafts: false,
        setShowDrafts: vi.fn(),
        goTo: vi.fn(),
        goToTab: vi.fn(),
        opens: () => true,
        openScheme: undefined,
        focusWorkerId: null,
        boardAsk: null,
    } as unknown as PanelItemContext;
}

beforeEach(() => {
    // Only the clock is fixed, so «today» cannot turn under the test at midnight.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 17, 12, 0));
    reads.days = [];
});

afterEach(() => {
    vi.useRealTimers();
});

describe('«Огляд › Сьогодні» on a chosen day', () => {
    it('draws today’s read, not the chosen day’s', () => {
        render(
            <PanelItemBody
                section="overview"
                tab="today"
                open={['today']}
                shape="cards"
                ctx={ctxOn('2026-11-16')}
            />,
            { wrapper: MemoryRouter },
        );

        expect(reads.days).toContain('2026-11-17');
        expect(screen.getByText('today: marks of 17')).toBeInTheDocument();
    });

    it('asks nothing more while the panel is on today', () => {
        render(
            <PanelItemBody
                section="overview"
                tab="today"
                open={['today']}
                shape="cards"
                ctx={ctxOn('2026-11-17')}
            />,
            { wrapper: MemoryRouter },
        );

        expect(reads.days).toEqual([]);
        expect(screen.getByText('today: marks of 17')).toBeInTheDocument();
    });

    it('leaves the other overview tabs on the panel’s day', () => {
        render(
            <PanelItemBody
                section="overview"
                tab="day"
                open={['day']}
                shape="cards"
                ctx={ctxOn('2026-11-16')}
            />,
            { wrapper: MemoryRouter },
        );

        expect(reads.days).toEqual([]);
        expect(screen.getByText('export: marks of 16')).toBeInTheDocument();
    });
});
