/**
 * «Стажування закінчено» — the reminder that a paper trainee is still one.
 *
 * The owner, 29.08.2026: somebody has to say that the trial days are worked and
 * the card still reads «Стажер». The server decides who is on the list
 * (`services/admin_incomplete.finished_paper_trainees`); what is asserted here
 * is that the row says how long it has been, that clicking it opens the card on
 * the field to change, and that the section is INVISIBLE on the ordinary day —
 * it lives in somebody else's tab, and an empty card there is furniture.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import TraineeEmploymentPanel from './TraineeEmploymentPanel';
import { staffApi, type TraineeEmployment } from '@/api/staff.api';
import { foremanApi } from '@/api/foreman.api';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getFinishedTrainees: vi.fn(), getSpecializations: vi.fn() } };
});
// The post under each name comes from the dictionary since «Е5», and the hook
// behind it reads the session to decide whether it may ask at all.
vi.mock('@/api/foreman.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/foreman.api')>();
    return { ...actual, foremanApi: { checkSession: vi.fn() } };
});

const person = (over: Partial<TraineeEmployment> = {}): TraineeEmployment => ({
    id: 1,
    full_name: 'Іваненко Іван',
    unique_code: '014',
    specialization: 'solderer',
    days: 5,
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
    return render(<TraineeEmploymentPanel onOpen={onOpen} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: ['register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
});

describe('TraineeEmploymentPanel', () => {
    it('says how many days have been worked, in words that agree with the number', async () => {
        vi.mocked(staffApi.getFinishedTrainees).mockResolvedValue([
            person({ days: 5 }),
            person({ id: 2, full_name: 'Петренко Петро', unique_code: '015', days: 21 }),
            person({ id: 3, full_name: 'Сидоренко Сидір', unique_code: '016', days: 12 }),
        ]);
        renderPanel();

        expect(await screen.findByText('5 днів')).toBeInTheDocument();
        expect(screen.getByText('21 день')).toBeInTheDocument();
        expect(screen.getByText('12 днів')).toBeInTheDocument();
    });

    it('opens the card of whoever was clicked', async () => {
        const user = userEvent.setup();
        const subject = person();
        vi.mocked(staffApi.getFinishedTrainees).mockResolvedValue([subject]);
        renderPanel();

        await user.click(
            await screen.findByRole('button', { name: 'Змінити оформлення: Іваненко Іван' }),
        );

        expect(onOpen).toHaveBeenCalledWith(subject);
    });

    it('draws nothing at all when nobody is waiting to be re-filed', async () => {
        // Unlike «До заповнення» beside it, whose emptiness is the good news:
        // this one interrupts, and on most days it has nothing to interrupt
        // about.
        vi.mocked(staffApi.getFinishedTrainees).mockResolvedValue([]);
        const { container } = renderPanel();

        await waitFor(() => expect(staffApi.getFinishedTrainees).toHaveBeenCalled());
        expect(screen.queryByText('Стажування закінчено')).not.toBeInTheDocument();
        expect(container).toBeEmptyDOMElement();
    });

    it('still speaks when the request failed', async () => {
        // A section that vanished on a failed request would be telling HR
        // there is nobody to re-file, which is a claim it cannot make.
        vi.mocked(staffApi.getFinishedTrainees).mockRejectedValue(new Error('503 Service'));
        renderPanel();

        await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('503 Service'));
    });

    /**
     * «Е5». A trainee post is exactly the kind the director types in the panel
     * — «Стажер мотальника» is a row in the dictionary, not a seeded code — so
     * this list is where a raw slug would have shown up first.
     */
    it('names a post the director typed, and falls back for a code the dictionary lacks', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'stazher_motalnyka', label: 'Стажер мотальника' }],
        });
        vi.mocked(staffApi.getFinishedTrainees).mockResolvedValue([
            person({ specialization: 'stazher_motalnyka' }),
            person({
                id: 2,
                full_name: 'Петренко Петро',
                unique_code: '015',
                specialization: 'senior_welder',
            }),
        ]);
        renderPanel();

        expect(await screen.findByText('Стажер мотальника')).toBeInTheDocument();
        expect(screen.queryByText('stazher_motalnyka')).not.toBeInTheDocument();
        expect(screen.getByText('Старший зварник')).toBeInTheDocument();
    });
});
