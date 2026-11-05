import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi } from '@/api/staff.api';
import { ToastProvider } from '@/components/ui';
import ShiftScheduleCard from './ShiftScheduleCard';

vi.mock('@/api/staff.api', () => ({
    staffApi: { getShiftSchedule: vi.fn(), setShiftSchedule: vi.fn() },
}));

const STORED = { shift_start: '08:45', seat_notice_minutes: 30, notice_at: '08:15' };

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ShiftScheduleCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

const minutesField = () => screen.findByLabelText('Повідомляти про стіл за N хв до початку');
const save = () => screen.getByRole('button', { name: 'Зберегти час' });

describe('ShiftScheduleCard', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(staffApi.getShiftSchedule).mockResolvedValue(STORED);
    });

    it('shows the stored values and the time the server computed, with nothing to save', async () => {
        renderCard();
        expect(await minutesField()).toHaveValue(30);
        expect(screen.getByLabelText('Початок зміни')).toHaveValue('08:45');
        expect(screen.getByText('08:15')).toBeInTheDocument();
        expect(save()).toBeDisabled();
    });

    it('offers no way to switch the message off', async () => {
        renderCard();
        await minutesField();
        expect(screen.queryByRole('switch')).toBeNull();
        expect(screen.queryByRole('checkbox')).toBeNull();
    });

    it('saves both values, then shows the new time and drops what was typed', async () => {
        vi.mocked(staffApi.setShiftSchedule).mockResolvedValue({
            shift_start: '08:45',
            seat_notice_minutes: 15,
            notice_at: '08:30',
        });
        const user = userEvent.setup();
        renderCard();
        const field = await minutesField();
        await user.clear(field);
        await user.type(field, '15');
        await user.click(save());
        await waitFor(() => expect(staffApi.setShiftSchedule).toHaveBeenCalledWith('08:45', 15));
        expect(await screen.findByText('08:30')).toBeInTheDocument();
        expect(field).toHaveValue(15);
        expect(save()).toBeDisabled();
    });

    it('says the server’s refusal word for word and keeps what was typed', async () => {
        const sentence = 'За 200 хв до 08:45 — це раніше 06:00.';
        vi.mocked(staffApi.setShiftSchedule).mockRejectedValue(new Error(sentence));
        const user = userEvent.setup();
        renderCard();
        const field = await minutesField();
        await user.clear(field);
        await user.type(field, '200');
        await user.click(save());
        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(field).toHaveValue(200);
        expect(screen.getByText('08:15')).toBeInTheDocument();
    });

    it('refuses a blank number before asking the server, and says what to type', async () => {
        const user = userEvent.setup();
        renderCard();
        const field = await minutesField();
        await user.clear(field);
        fireEvent.submit(save().closest('form')!);
        expect(await screen.findByRole('alert')).toHaveTextContent('цілим числом');
        expect(staffApi.setShiftSchedule).not.toHaveBeenCalled();
    });

    it('says the read failed rather than drawing an empty form', async () => {
        vi.mocked(staffApi.getShiftSchedule).mockRejectedValue(new Error('network'));
        renderCard();
        expect(await screen.findByText(/Не вдалося прочитати початок зміни/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зберегти час' })).toBeNull();
    });
});
