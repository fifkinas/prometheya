import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { authApi, type SelfAttendance } from '@/api/authService';
import MyAttendanceCard from './MyAttendanceCard';

vi.mock('@/api/authService', () => ({
    authApi: { getMyAttendance: vi.fn(), markMyAttendance: vi.fn() },
}));

const state = (over: Partial<SelfAttendance> = {}): SelfAttendance => ({
    date: '2026-08-27',
    allowed: true,
    marked: false,
    is_present: true,
    hours: 9,
    minutes: 0,
    absence_reason: null,
    locked: false,
    marked_at: null,
    ...over,
});

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<MyAttendanceCard />, { wrapper });
}

describe('MyAttendanceCard', () => {
    beforeEach(() => vi.clearAllMocks());

    it('sends the hours that are on screen', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state());
        vi.mocked(authApi.markMyAttendance).mockResolvedValue(
            state({ marked: true, hours: 7, minutes: 30, marked_at: '2026-08-27T16:00:00+03:00' }),
        );
        renderCard();

        const hours = await screen.findByLabelText('Мої години');
        await user.clear(hours);
        await user.type(hours, '7');
        await user.selectOptions(screen.getByLabelText('Мої хвилини'), '30');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(authApi.markMyAttendance).toHaveBeenCalledWith({
                is_present: true,
                hours: 7,
                minutes: 30,
            }),
        );
    });

    // «ДФ-1b» (02.10.2026), narrowed by «Х-10» (29.10.2026): the mark sits in
    // a draft with a real crew, so it reaches the board with that crew.
    it('names the crew a mark waits for when the draft holds one', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({
                marked: true,
                marked_at: '2026-10-29T08:00:00+03:00',
                shift_status: 'draft',
                crew_count: 4,
            }),
        );
        renderCard();

        expect(
            await screen.findByText(
                'Ви ведете зміну з бригадою (4 відмічено): ваша явка піде разом із нею після «Зберегти зміну».',
            ),
        ).toBeInTheDocument();
    });

    // A collapsed look-draft comes back closed: a plain saved mark, no warning.
    it('draws no such line once the shift holding the mark is closed', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({ marked: true, marked_at: '2026-10-29T08:00:00+03:00', shift_status: 'closed' }),
        );
        renderCard();

        expect(await screen.findByText('Моя явка сьогодні')).toBeInTheDocument();
        expect(screen.queryByText(/зміну з бригадою/)).not.toBeInTheDocument();
    });

    it('says what was recorded, not merely that something was', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state());
        vi.mocked(authApi.markMyAttendance).mockResolvedValue(
            state({ marked: true, hours: 9, minutes: 0, marked_at: '2026-08-27T16:00:00+03:00' }),
        );
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText(/Вашу явку записано: 9 год 0 хв/)).toBeInTheDocument();
    });

    it('sends no hours for a day somebody was not here', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state());
        vi.mocked(authApi.markMyAttendance).mockResolvedValue(
            state({ marked: true, is_present: false, hours: 0, marked_at: '2026-08-27T16:00:00Z' }),
        );
        renderCard();

        await user.click(await screen.findByLabelText('Я сьогодні на заводі'));
        // The hours box goes with the switch: nine hours beside «відсутній» is
        // a contradiction the timesheet would have to resolve on its own.
        expect(screen.queryByLabelText('Мої години')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(authApi.markMyAttendance).toHaveBeenCalledWith({
                is_present: false,
                hours: 0,
                minutes: 0,
            }),
        );
    });

    it('refuses a working day longer than a day', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state());
        renderCard();

        const hours = await screen.findByLabelText('Мої години');
        await user.clear(hours);
        await user.type(hours, '30');

        expect(screen.getByRole('alert')).toHaveTextContent('Годин має бути від 0 до 24');
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(authApi.markMyAttendance).not.toHaveBeenCalled();
    });

    it('shows a locked day as read-only and says who settled it', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({ marked: true, locked: true, hours: 4, marked_at: '2026-08-27T09:00:00Z' }),
        );
        renderCard();

        expect(await screen.findByText(/закріпив керівник/)).toBeInTheDocument();
        expect(screen.getByLabelText('Мої години')).toBeDisabled();
        expect(screen.queryByRole('button', { name: 'Зберегти' })).not.toBeInTheDocument();
    });

    it('is not on the screen at all for somebody who may not mark themselves', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state({ allowed: false }));
        const { container } = renderCard();

        await waitFor(() => expect(authApi.getMyAttendance).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    it('asks for an unanswered day instead of merely reporting it', async () => {
        // One card among a dozen on «Огляд». Neutral, it is scrolled past —
        // which is how these people's hours went missing from the timesheet
        // before the card existed at all.
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(state());
        renderCard();

        expect(await screen.findByText('Відмітьте свою явку')).toBeInTheDocument();
        expect(screen.queryByText('Моя явка сьогодні')).not.toBeInTheDocument();
    });

    it('goes back to reporting once the day has an answer', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({ marked: true, hours: 8, marked_at: '2026-08-27T09:00:00Z' }),
        );
        renderCard();

        expect(await screen.findByText('Моя явка сьогодні')).toBeInTheDocument();
        expect(screen.queryByText('Відмітьте свою явку')).not.toBeInTheDocument();
    });

    it('does not ask a locked day for an answer nobody can give', async () => {
        // Unmarked and locked at once — a director settled the day as an
        // absence with no row of this person's own. The card has no control to
        // offer, so pressing for one would be advice that cannot be taken.
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({ marked: true, locked: true, marked_at: '2026-08-27T09:00:00Z' }),
        );
        renderCard();

        expect(await screen.findByText(/закріпив керівник/)).toBeInTheDocument();
        expect(screen.queryByText('Відмітьте свою явку')).not.toBeInTheDocument();
    });

    it('still shows the day to somebody whose switch was turned off after it was marked', async () => {
        vi.mocked(authApi.getMyAttendance).mockResolvedValue(
            state({ allowed: false, marked: true, hours: 6, marked_at: '2026-08-27T09:00:00Z' }),
        );
        renderCard();

        expect(await screen.findByText(/день записав хтось інший/)).toBeInTheDocument();
        expect(screen.getByLabelText('Мої години')).toHaveValue('6');
    });

    // «ДФ-3» (16.11.2026): a supervisor's own mark never waits in a draft, so
    // the card stops promising it goes with the crew and names what still does.
    describe('when the own mark never waits («ДФ-3»)', () => {
        const OTHERS = (n: number, word: string) =>
            `У вашій чернетці «Зміна › Години» - ${n} ${word} інших людей. ` +
            'Вони не зараховані, доки ви не натиснете там «Зберегти зміну». ' +
            'Одну людину можна зарахувати й без здачі - з її картки, блок «Явка».';

        it.each([
            [1, 'відмітка'],
            [3, 'відмітки'],
            [5, 'відміток'],
            [12, 'відміток'],
        ])('counts %i other marks in the draft as «%s»', async (count, word) => {
            vi.mocked(authApi.getMyAttendance).mockResolvedValue(
                state({
                    marked: true,
                    marked_at: '2026-11-16T09:00:00+02:00',
                    shift_status: 'closed',
                    own_never_waits: true,
                    draft_others: count,
                }),
            );
            renderCard();

            expect(await screen.findByText(OTHERS(count, word))).toBeInTheDocument();
            expect(screen.queryByText(/піде разом із нею/)).not.toBeInTheDocument();
        });

        it('says nothing about a draft that holds nobody else', async () => {
            vi.mocked(authApi.getMyAttendance).mockResolvedValue(
                state({
                    marked: true,
                    marked_at: '2026-11-16T09:00:00+02:00',
                    shift_status: 'closed',
                    own_never_waits: true,
                    draft_others: 0,
                }),
            );
            renderCard();

            expect(await screen.findByText('Моя явка сьогодні')).toBeInTheDocument();
            expect(screen.queryByText(/У вашій чернетці/)).not.toBeInTheDocument();
            expect(screen.queryByText(/піде разом із нею/)).not.toBeInTheDocument();
        });

        it('asks for one more save when the row still sits in a draft', async () => {
            vi.mocked(authApi.getMyAttendance).mockResolvedValue(
                state({
                    marked: true,
                    marked_at: '2026-11-16T09:00:00+02:00',
                    shift_status: 'draft',
                    crew_count: 2,
                    own_never_waits: true,
                    draft_others: 2,
                }),
            );
            renderCard();

            expect(
                await screen.findByText(
                    'Ваша явка збережена в чернетці й ще не зарахована - натисніть «Зберегти» ще раз.',
                ),
            ).toBeInTheDocument();
            expect(screen.queryByText(/піде разом із нею/)).not.toBeInTheDocument();
        });

        it("keeps today's card word for word without the flag", async () => {
            vi.mocked(authApi.getMyAttendance).mockResolvedValue(
                state({
                    marked: true,
                    marked_at: '2026-11-16T09:00:00+02:00',
                    shift_status: 'draft',
                    crew_count: 4,
                    draft_others: 4,
                }),
            );
            renderCard();

            expect(
                await screen.findByText(
                    'Ви ведете зміну з бригадою (4 відмічено): ваша явка піде разом із нею після «Зберегти зміну».',
                ),
            ).toBeInTheDocument();
            expect(screen.queryByText(/У вашій чернетці/)).not.toBeInTheDocument();
            expect(screen.queryByText(/ще не зарахована/)).not.toBeInTheDocument();
        });
    });
});
