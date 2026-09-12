import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import TraineePromotionsPanel from './TraineePromotionsPanel';
import type { StaffMember } from '@/api/admin.api';
import { staffApi, type TraineePromotion } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getTraineePromotions: vi.fn(),
        resolveTraineePromotion: vi.fn(),
        failTraineePromotion: vi.fn(),
    },
}));

const QUESTION: TraineePromotion = {
    id: 7,
    worker_id: 3,
    worker_name: 'Коваль Петро',
    spec_code: 'trial_solderer',
    spec_label: 'Стажер паяльщик',
    qualifying_days: 5,
    ended_on: '2026-09-01',
    choices: [
        { code: 'solderer', label: 'Паяльщик' },
        { code: 'connector', label: "З'єднувач" },
    ],
};

const PERSON: StaffMember = {
    id: 3,
    full_name: 'Коваль Петро',
    unique_code: '027',
    specialization: 'trial_solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    employment_kind: null,
    internship_started_on: '2026-08-12',
    internship_ended_on: null,
};

const loadData = vi.fn();

function renderPanel(workers: StaffMember[] = [PERSON]) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<TraineePromotionsPanel workers={workers} loadData={loadData} />, { wrapper });
}

/** Pick a post and press through the confirmation to the actual write. */
async function answer(user: ReturnType<typeof userEvent.setup>, label: string) {
    await user.selectOptions(await screen.findByLabelText('Нова посада'), label);
    await user.click(screen.getByRole('button', { name: 'Змінити посаду' }));
    await user.click(await screen.findByRole('button', { name: 'Так, змінити посаду' }));
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('TraineePromotionsPanel', () => {
    it('takes up no room at all on a day nobody finished a trial', async () => {
        // The ordinary day. This is an interruption in somebody else's section,
        // and «нікого немає» is not worth a card.
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([]);
        const { container } = renderPanel();

        await waitFor(() => expect(staffApi.getTraineePromotions).toHaveBeenCalled());
        expect(container).toBeEmptyDOMElement();
    });

    it('names the person, the days served and the day the trial ran out', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderPanel();

        expect(await screen.findByText('Коваль Петро')).toBeInTheDocument();
        expect(screen.getByText(/5 робочих днів на посаді «Стажер паяльщик»/)).toBeInTheDocument();
        expect(screen.getByText(/Термін вийшов 01\.09\.2026/)).toBeInTheDocument();
        // From the roster this section already holds — the question itself
        // carries no start date, because the tablets are shown no office
        // columns at all.
        expect(screen.getByText(/Стажується з 12\.08\.2026/)).toBeInTheDocument();
    });

    it('offers exactly the posts the server named and nothing else', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderPanel();

        const field = await screen.findByLabelText('Нова посада');

        expect(
            Array.from(field.querySelectorAll('option'))
                .filter((o) => o.value !== '')
                .map((o) => o.textContent),
        ).toEqual(['Паяльщик', "З'єднувач"]);
    });

    /**
     * The office door to «Не пройшов стажування» («К-N16»). Same act as the
     * tablet's, same typed surname: it takes the person off the floor, and HR
     * works through this panel all day with the ordinary answer one button
     * away.
     */
    it('ends a trial that was not passed, once the surname is typed', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.failTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            outcome: 'failed',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));
        const go = await screen.findByRole('button', { name: 'Так, зняти з роботи' });
        expect(go).toBeDisabled();

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити, введіть «Коваль»/), 'Коваль');
        await userEvent.click(go);

        await waitFor(() => {
            expect(staffApi.failTraineePromotion).toHaveBeenCalledWith(7);
        });
        expect(staffApi.resolveTraineePromotion).not.toHaveBeenCalled();
    });

    /**
     * «К-N16b», owner 12.09.2026: these people are never called archived —
     * not in the question HR is asked, and not in what it says afterwards.
     * They have a tab of their own, and both sentences name it.
     */
    it('names the tab the card lands in, and never calls it an archive', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.failTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            outcome: 'failed',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Не пройшли стажування');
        expect(dialog).not.toHaveTextContent(/архів/i);

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Коваль');
        await userEvent.click(screen.getByRole('button', { name: 'Так, зняти з роботи' }));

        expect(
            await screen.findByText(/Картка у вкладці «Не пройшли стажування»/),
        ).toBeInTheDocument();
    });

    it('says so instead of offering a dead dropdown when nothing qualifies', async () => {
        // Every post the dictionary named for this trial has since been retired
        // or turned into a trial post of its own.
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([{ ...QUESTION, choices: [] }]);
        renderPanel();

        expect(await screen.findByText(/немає жодної придатної посади/)).toBeInTheDocument();
        expect(screen.queryByLabelText('Нова посада')).not.toBeInTheDocument();
    });

    it('asks before it changes anybody, and sends what was chosen', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.resolveTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            chosen_spec: 'solderer',
            chosen_label: 'Паяльщик',
        });
        renderPanel();

        await user.selectOptions(await screen.findByLabelText('Нова посада'), 'Паяльщик');
        await user.click(screen.getByRole('button', { name: 'Змінити посаду' }));

        // The rights reset is part of what is being agreed to, so the question
        // has to say so before the press, not report it afterwards.
        expect(await screen.findByText(/права стануть базовими/)).toBeInTheDocument();
        expect(staffApi.resolveTraineePromotion).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Так, змінити посаду' }));

        await waitFor(() =>
            expect(staffApi.resolveTraineePromotion).toHaveBeenCalledWith(7, 'solderer'),
        );
    });

    it('changes nobody when the question is declined', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderPanel();

        await user.selectOptions(await screen.findByLabelText('Нова посада'), 'Паяльщик');
        await user.click(screen.getByRole('button', { name: 'Змінити посаду' }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(staffApi.resolveTraineePromotion).not.toHaveBeenCalled();
    });

    it('names the person and the new post once the server has agreed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.resolveTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            chosen_spec: 'connector',
            chosen_label: "З'єднувач",
        });
        renderPanel();

        await answer(user, "З'єднувач");

        expect(await screen.findByText(/Коваль Петро — тепер «З'єднувач»/)).toBeInTheDocument();
        // The post decides where somebody stands in every roster (invariant
        // 28), so the list beside this panel has to be refetched.
        expect(loadData).toHaveBeenCalled();
    });

    it('says why the server refused instead of reporting a change that never happened', async () => {
        // Invariant 29. A 409 here is another door answering a second earlier
        // — the row goes away on its own, and this only says where it went.
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.resolveTraineePromotion).mockRejectedValue(
            new Error('Це вже вирішив(ла) Бригадир Перший: «Паяльщик»'),
        );
        renderPanel();

        await answer(user, "З'єднувач");

        expect(await screen.findByText(/Це вже вирішив\(ла\) Бригадир Перший/)).toBeInTheDocument();
        expect(screen.queryByText(/тепер «/)).not.toBeInTheDocument();
        expect(loadData).not.toHaveBeenCalled();
    });

    it('keeps speaking when the list itself could not be read', async () => {
        // A panel that vanished on a failed request would tell HR there is
        // nobody waiting, which is a claim it cannot make.
        vi.mocked(staffApi.getTraineePromotions).mockRejectedValue(new Error('Сервер недоступний'));
        renderPanel();

        expect(await screen.findByRole('alert')).toHaveTextContent('Сервер недоступний');
    });

    it('still asks about somebody whose card this viewer cannot see the dates of', async () => {
        // The start date rides on export_salary. Without it the row says the
        // rest of the sentence and still answers.
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderPanel([]);

        expect(await screen.findByText('Коваль Петро')).toBeInTheDocument();
        expect(screen.queryByText(/Стажується з/)).not.toBeInTheDocument();
        expect(screen.getByLabelText('Нова посада')).toBeInTheDocument();
    });
});
