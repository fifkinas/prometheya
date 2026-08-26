/**
 * «Статуси бригадирів»: recalling a shift, and handing one in for its foreman.
 *
 * The submit-for-foreman button exists because a tablet dies mid-shift and the
 * 17:40 export does not wait. It is also management writing into somebody
 * else's timesheet, so what these tests pin is where it may appear at all: on
 * a draft, and only for a viewer who holds `override_attendance` — an elite
 * foreman reaches this panel without that right and the server refuses him,
 * so the button must not be there to tease a 403.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import LiveShiftsPanel from './LiveShiftsPanel';
import { directorApi, type ShiftLiveStatus } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        closeShift: vi.fn(),
        reopenShift: vi.fn(),
    },
}));

const DRAFT: ShiftLiveStatus = {
    foreman_id: 7,
    foreman_name: 'Погорєлов Іван Петрович',
    shift_id: 491,
    status: 'draft',
    submitted_at: '-',
    last_activity: '11:20',
};

const CLOSED: ShiftLiveStatus = {
    ...DRAFT,
    foreman_id: 8,
    status: 'closed',
    submitted_at: '07:16',
};

const NOT_STARTED: ShiftLiveStatus = {
    foreman_id: 9,
    foreman_name: 'Шпак Олена Іванівна',
    shift_id: null,
    status: 'not_started',
    submitted_at: '-',
};

/** The real toast and the real confirm take part: the guards ARE the wiring. */
function makeWrapper() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
}

function renderPanel(shifts: ShiftLiveStatus[], canSubmitForForeman = true) {
    return render(
        <LiveShiftsPanel visibleLiveShifts={shifts} canSubmitForForeman={canSubmitForForeman} />,
        { wrapper: makeWrapper() },
    );
}

const SUBMIT = /Здати зміну за бригадира/;
/** queryBy for the absence cases, getBy for the click ones — the click must fail loudly. */
const submitButton = () => screen.queryByRole('button', { name: SUBMIT });
const clickSubmit = (user: ReturnType<typeof userEvent.setup>) =>
    user.click(screen.getByRole('button', { name: SUBMIT }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.closeShift).mockResolvedValue({ status: 'success' });
    vi.mocked(directorApi.reopenShift).mockResolvedValue({ status: 'success' });
});

describe('submitting a shift for its foreman', () => {
    it('hands the draft in once the consequences are confirmed', async () => {
        const user = userEvent.setup();
        renderPanel([DRAFT]);

        await clickSubmit(user);
        await user.click(await screen.findByRole('button', { name: 'Здати' }));

        await waitFor(() => expect(directorApi.closeShift).toHaveBeenCalledWith(491));
    });

    it('says whose day is about to go into the timesheet before it does', async () => {
        const user = userEvent.setup();
        renderPanel([DRAFT]);

        await clickSubmit(user);

        expect(await screen.findByText(/Здати зміну за Погорєлов/)).toBeInTheDocument();
        expect(directorApi.closeShift).not.toHaveBeenCalled();
    });

    it('sends nothing when the confirmation is declined', async () => {
        const user = userEvent.setup();
        renderPanel([DRAFT]);

        await clickSubmit(user);
        await user.click(await screen.findByRole('button', { name: /Скасувати/ }));

        await waitFor(() => expect(directorApi.closeShift).not.toHaveBeenCalled());
    });

    it('offers nothing to submit on a shift that is already in', () => {
        renderPanel([CLOSED]);
        expect(submitButton()).not.toBeInTheDocument();
    });

    it('offers nothing on a foreman who never opened his panel', () => {
        renderPanel([NOT_STARTED]);
        expect(submitButton()).not.toBeInTheDocument();
    });

    it('hides the button from a viewer who may not rewrite another person’s day', () => {
        renderPanel([DRAFT], false);
        expect(submitButton()).not.toBeInTheDocument();
        // The recall is a separate right and stays where it was.
        expect(screen.queryByRole('button', { name: /Переглянути звіт/ })).toBeInTheDocument();
    });
});
