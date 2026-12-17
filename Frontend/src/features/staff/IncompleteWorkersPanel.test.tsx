/**
 * «До заповнення» — the worklist HR walks the shop with.
 *
 * The owner, 27.08.2026: opening sixty cards to find the four with no telephone
 * number is not a job. The server decides who is on this list
 * (`services/admin_incomplete.py`); what is asserted here is that the row says
 * WHICH blanks it is about, and that clicking it hands those blanks to the card
 * rather than making the reader remember them.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import IncompleteWorkersPanel from './IncompleteWorkersPanel';
import { staffApi, type IncompleteWorker } from '@/api/staff.api';
import { foremanApi } from '@/api/foreman.api';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getIncompleteWorkers: vi.fn(), getSpecializations: vi.fn() } };
});
// The post under each name is resolved through the dictionary since «Е5», and
// the hook behind it reads the session to decide whether it may ask at all.
vi.mock('@/api/foreman.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/foreman.api')>();
    return { ...actual, foremanApi: { checkSession: vi.fn() } };
});

const person = (over: Partial<IncompleteWorker> = {}): IncompleteWorker => ({
    id: 1,
    full_name: 'Іваненко Іван',
    unique_code: '014',
    specialization: 'solderer',
    missing: ['phone'],
    photo_version: null,
    ...over,
});

const onOpen = vi.fn();

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<IncompleteWorkersPanel onOpen={onOpen} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: ['register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
});

describe('IncompleteWorkersPanel', () => {
    it('names every blank in Ukrainian instead of counting them', async () => {
        // «бракує 3» tells the reader to open the card to find out what, which
        // is the click this tab exists to save.
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([
            person({ missing: ['photo', 'phone', 'employment_kind'] }),
        ]);
        renderPanel();

        expect(await screen.findByText('фото')).toBeInTheDocument();
        expect(screen.getByText('телефон')).toBeInTheDocument();
        expect(screen.getByText('оформлення')).toBeInTheDocument();
    });

    it('names the two office dates by what they are («Ж-11»)', async () => {
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([
            person({ missing: ['employment_kind_since', 'employed_since'] }),
        ]);
        renderPanel();

        expect(await screen.findByText('дата оформлення')).toBeInTheDocument();
        expect(screen.getByText('перший робочий день')).toBeInTheDocument();
    });

    it('hands the blanks to the card when the row is clicked', async () => {
        const user = userEvent.setup();
        const subject = person({ missing: ['phone', 'employed_since'] });
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([subject]);
        renderPanel();

        await user.click(
            await screen.findByRole('button', { name: 'Дозаповнити картку: Іваненко Іван' }),
        );

        expect(onOpen).toHaveBeenCalledWith(subject);
    });

    it('says the work is done rather than showing an empty card', async () => {
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([]);
        renderPanel();

        expect(await screen.findByText('Усі картки заповнені')).toBeInTheDocument();
    });

    it('says why it is empty when the request failed', async () => {
        // The difference that matters: «нікого немає» and «не завантажилось»
        // look identical on an empty list, and one of them means the paperwork
        // is done while the other means nobody is looking at it.
        vi.mocked(staffApi.getIncompleteWorkers).mockRejectedValue(new Error('503 Service'));
        renderPanel();

        await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('503 Service'));
        expect(screen.queryByText('Усі картки заповнені')).not.toBeInTheDocument();
    });

    /**
     * «Е5»: the row carries an English slug, and this list is where a new hire
     * on a post the director typed last week is most likely to be standing.
     */
    it('names a post the director typed, and falls back for a code the dictionary lacks', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'motalnyk', label: 'Мотальник' }],
        });
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([
            person({ specialization: 'motalnyk' }),
            person({ id: 2, full_name: 'Петренко Петро', specialization: 'senior_welder' }),
        ]);
        renderPanel();

        expect(await screen.findByText('Мотальник')).toBeInTheDocument();
        expect(screen.queryByText('motalnyk')).not.toBeInTheDocument();
        // Not in the dictionary — a management job title or a retired post —
        // so the map compiled into the bundle answers, as it always did.
        expect(screen.getByText('Старший зварник')).toBeInTheDocument();
    });

    it('reads the shipped map alone for a viewer who may not read the dictionary', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            permissions: ['view_all_logs'],
        });
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Мотальник' }],
        });
        vi.mocked(staffApi.getIncompleteWorkers).mockResolvedValue([
            person({ specialization: 'solderer' }),
        ]);
        renderPanel();

        expect(await screen.findByText('Паяльщик')).toBeInTheDocument();
        expect(staffApi.getSpecializations).not.toHaveBeenCalled();
    });
});
