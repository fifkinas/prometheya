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

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getIncompleteWorkers: vi.fn() } };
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
});
