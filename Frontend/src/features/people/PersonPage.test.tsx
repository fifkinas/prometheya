import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { peopleApi, type PersonProfileData } from '@/api/people.api';

import PersonPage from './PersonPage';

/**
 * `/panel/people/:id` («Р-27» pass 3): the card on top, today's dossier under
 * it. The dossier itself is `WorkerDossier`'s own business and is stubbed;
 * what is held here is that the page draws both, and says so in a sentence
 * when the dossier's row is not in the viewer's floor read.
 */

vi.mock('@/api/people.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/people.api')>();
    return { ...actual, peopleApi: { profile: vi.fn(), myProfile: vi.fn() } };
});

vi.mock('@/features/auth/hooks/useManagementSession', () => ({
    useManagementSession: () => ({
        isLoading: false,
        isReady: true,
        workerId: '9001',
        role: 'director',
        rank: 100,
        permissions: ['access_control_panel', 'export_salary'],
        guards: null,
    }),
}));

const floor = vi.hoisted(() => ({
    workers: [{ id: 17, full_name: 'Тарас Мельничук' }] as { id: number; full_name: string }[],
}));

vi.mock('@/features/control-panel/sections/useDirectorData', () => ({
    useDirectorData: () => ({
        data: { workers: floor.workers, liveAttendance: [], liveShifts: [] },
        isLoading: false,
        refetch: vi.fn(),
    }),
}));

vi.mock('@/features/control-panel/sections/WorkerDossier', () => ({
    default: ({ worker, frame }: { worker: { full_name: string }; frame: string }) => (
        <div>
            dossier-stub {worker.full_name} {frame}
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
    today: null,
    rates: [{ post: 'Зварювальник', grade: 'Стандарт', hourly: 150 }],
    month: null,
    journal: [],
};

function renderPage(path: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[path]}>
                <Routes>
                    <Route path="/panel/people/:id" element={<PersonPage />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.mocked(peopleApi.profile).mockReset();
    vi.mocked(peopleApi.profile).mockResolvedValue(card);
    floor.workers = [{ id: 17, full_name: 'Тарас Мельничук' }];
});

describe('PersonPage', () => {
    it('draws the card and the dossier under it, in the page frame', async () => {
        renderPage('/panel/people/17');

        expect(await screen.findByRole('heading', { name: 'Тарас Мельничук' })).toBeInTheDocument();
        expect(screen.getByRole('region', { name: 'Ставки' })).toBeInTheDocument();
        expect(screen.getByText('dossier-stub Тарас Мельничук page')).toBeInTheDocument();
        expect(peopleApi.profile).toHaveBeenCalledWith(17);
        expect(screen.getByRole('link', { name: 'Панель керування' })).toHaveAttribute(
            'href',
            '/control-panel',
        );
    });

    it('says in a sentence when the dossier’s row is not in the floor read', async () => {
        floor.workers = [];
        renderPage('/panel/people/17');

        expect(
            await screen.findByText('Досьє цієї людини немає у вашому списку панелі керування.'),
        ).toBeInTheDocument();
    });

    it('draws inside the panel when the panel hands it the person', async () => {
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const { container } = render(
            <QueryClientProvider client={client}>
                <MemoryRouter initialEntries={['/panel/people/17']}>
                    <PersonPage workerId={17} inPanel />
                </MemoryRouter>
            </QueryClientProvider>,
        );

        expect(await screen.findByRole('heading', { name: 'Тарас Мельничук' })).toBeInTheDocument();
        expect(peopleApi.profile).toHaveBeenCalledWith(17);
        // The way back is the panel's «Люди», and the frame is the panel's.
        expect(screen.getByRole('link', { name: 'Люди' })).toHaveAttribute(
            'href',
            '/panel/people/people',
        );
        expect(screen.queryByRole('link', { name: 'Панель керування' })).not.toBeInTheDocument();
        const frame = container.firstElementChild as HTMLElement;
        expect(frame.className).not.toMatch(/min-h-screen|bg-canvas|px-4/);
    });

    it('reads nothing for an address with no number in it', () => {
        renderPage('/panel/people/abc');

        expect(screen.getByRole('alert')).toHaveTextContent('У посиланні немає номера картки');
        expect(peopleApi.profile).not.toHaveBeenCalled();
    });
});
