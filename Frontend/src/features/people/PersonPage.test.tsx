import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { peopleApi, type PersonProfileData } from '@/api/people.api';
import { PanelDayContext, type PanelDay } from '@/features/panel/panelDay';

import PersonPage from './PersonPage';

/**
 * `/panel/people/<id>` — the one card as a page («Р-27d» 3d-1, R4): the back
 * link «Люди», then the person's body (`PersonPageBody`, tested on its own and
 * stubbed here), with the drawer's card at the head of «Дані» for a reader the
 * server reads cards for. What is held here is what the page hands the body,
 * and the sentence it says when the person is not in the viewer's floor read.
 */

vi.mock('@/api/people.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/people.api')>();
    return { ...actual, peopleApi: { profile: vi.fn(), myProfile: vi.fn() } };
});

const session = vi.hoisted(() => ({
    permissions: ['access_control_panel', 'submit_reports', 'export_salary'] as string[],
}));

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: () => ({
        isLoading: false,
        isReady: true,
        workerId: '9001',
        role: 'director',
        rank: 100,
        permissions: session.permissions,
        guards: null,
    }),
}));

const floor = vi.hoisted(() => ({
    workers: [{ id: 17, full_name: 'Тарас Мельничук' }] as { id: number; full_name: string }[],
    /** The day each read was asked for. */
    days: [] as string[],
}));

vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: (_code: string, day: string) => {
        floor.days.push(day);
        return {
            data: { workers: floor.workers, liveAttendance: [], liveShifts: [] },
            isLoading: false,
            refetch: vi.fn(),
        };
    },
}));

vi.mock('./PersonPageBody', () => ({
    default: ({
        worker,
        profile,
        highlightFields,
        canSeePay,
        attDate,
    }: {
        worker: { full_name: string };
        attDate: string;
        profile?: unknown;
        highlightFields?: readonly string[];
        canSeePay: boolean;
    }) => (
        <div>
            <p>body-stub {worker.full_name}</p>
            <p>pay:{String(canSeePay)}</p>
            <p>day:{attDate}</p>
            <p>highlight:{(highlightFields ?? []).join('+') || 'none'}</p>
            {profile ? <div>{profile as ReactNode}</div> : <p>no-card</p>}
        </div>
    ),
}));

const card: PersonProfileData = {
    person: {
        id: 17,
        full_name: 'Тарас Мельничук',
        photo_version: null,
        tab_no: '117',
        posts: ['Зварювальник'],
        table: null,
        foreman: null,
        is_self: false,
    },
    badge: { available: false },
    page: true,
    off_roster: null,
    today: null,
    rates: [{ post: 'Зварювальник', grade: 'Стандарт', hourly: 150 }],
    month: null,
    journal: [],
};

function renderPage(state?: unknown, panelDay?: PanelDay) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const page = <PersonPage workerId={17} inPanel />;
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[{ pathname: '/panel/people/17', state }]}>
                {panelDay ? (
                    <PanelDayContext.Provider value={panelDay}>{page}</PanelDayContext.Provider>
                ) : (
                    page
                )}
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.mocked(peopleApi.profile).mockReset();
    vi.mocked(peopleApi.profile).mockResolvedValue(card);
    floor.workers = [{ id: 17, full_name: 'Тарас Мельничук' }];
    floor.days = [];
    session.permissions = ['access_control_panel', 'submit_reports', 'export_salary'];
});

describe('PersonPage', () => {
    it('draws the body, with the drawer’s card at the head of it', async () => {
        renderPage();

        expect(screen.getByText('body-stub Тарас Мельничук')).toBeInTheDocument();
        expect(await screen.findByRole('region', { name: 'Ставки' })).toBeInTheDocument();
        expect(peopleApi.profile).toHaveBeenCalledWith(17);
        expect(screen.getByText('pay:true')).toBeInTheDocument();
    });

    it('goes back to «Люди › Список», inside the panel’s own frame', () => {
        const { container } = renderPage();

        expect(screen.getByRole('link', { name: 'Люди' })).toHaveAttribute(
            'href',
            '/panel/people/list',
        );
        expect(screen.queryByRole('link', { name: 'Панель керування' })).not.toBeInTheDocument();
        const frame = container.firstElementChild as HTMLElement;
        expect(frame.className).not.toMatch(/min-h-screen|bg-canvas|px-4/);
    });

    it('asks no card for a reader the server reads none for, and still draws the tabs', () => {
        // HR: no submit_reports, so `person_profile.subject_for` would answer
        // its refusal at the top of every page.
        session.permissions = ['view_all_logs', 'register_workers'];
        renderPage();

        expect(screen.getByText('body-stub Тарас Мельничук')).toBeInTheDocument();
        expect(screen.getByText('no-card')).toBeInTheDocument();
        expect(screen.getByText('pay:false')).toBeInTheDocument();
        expect(peopleApi.profile).not.toHaveBeenCalled();
    });

    it('rings the blanks «До заповнення» sent it to', () => {
        renderPage({ highlight: ['phone', 'employment_kind'] });

        expect(screen.getByText('highlight:phone+employment_kind')).toBeInTheDocument();
    });

    it('rings nothing for a state that is not a list of tags', () => {
        renderPage({ highlight: 'phone' });

        expect(screen.getByText('highlight:none')).toBeInTheDocument();
    });

    it('says in a sentence when the person is not in the floor read', async () => {
        floor.workers = [];
        renderPage();

        expect(
            await screen.findByText('Цієї людини немає у вашому списку «Люди».'),
        ).toBeInTheDocument();
        // The card still answers for whoever the server reads cards for.
        expect(await screen.findByRole('region', { name: 'Ставки' })).toBeInTheDocument();
    });

    // «Р-27m» (P-156 D4): the card follows the panel's day, not today.
    it('reads the panel’s day, and hands the body that day', () => {
        renderPage(undefined, {
            day: '2026-11-16',
            today: '2026-11-17',
            isToday: false,
            setDay: vi.fn(),
        });

        expect(floor.days.at(-1)).toBe('2026-11-16');
        expect(screen.getByText('day:2026-11-16')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'День панелі: понеділок, 16 листопада. Змінити' }),
        ).toBeInTheDocument();
    });
});
