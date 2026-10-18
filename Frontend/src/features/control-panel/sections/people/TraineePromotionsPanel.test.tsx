import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import TraineePromotionsPanel, { TraineeStagesPanel } from './TraineePromotionsPanel';
import type { StaffMember } from '@/api/admin.api';
import { staffApi, type TraineePromotion } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getTraineePromotions: vi.fn(),
        resolveTraineePromotion: vi.fn(),
        failTraineePromotion: vi.fn(),
        extendTraineePromotion: vi.fn(),
        endTraineeStage: vi.fn(),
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

function renderPanel(workers: StaffMember[] = [PERSON], mayEndTrial = true) {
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
    return render(
        <TraineePromotionsPanel workers={workers} loadData={loadData} mayEndTrial={mayEndTrial} />,
        { wrapper },
    );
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

    /**
     * «Р-17», owner 20.09.2026: the second ending is for «Груп лідер» and
     * above. HR registers trainees and promotes them here all day; the button
     * the service would refuse her is replaced by the name of who presses it.
     */
    it('says who ends a trial instead of offering a button the server refuses', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        renderPanel([PERSON], false);

        expect(
            await screen.findByText('Позначити «Не пройшов стажування» може груп лідер або вище.'),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Не пройшов стажування' }),
        ).not.toBeInTheDocument();
        // Promoting stays hers.
        expect(screen.getByRole('button', { name: 'Змінити посаду' })).toBeInTheDocument();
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
            expect(staffApi.resolveTraineePromotion).toHaveBeenCalledWith(7, {
                chosenSpec: 'solderer',
            }),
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

/**
 * «Р-20»: the office door asks the tablet's question the same way — the group
 * first, the post second, the group's «типова посада» as an answer of its own.
 */
describe('TraineePromotionsPanel — group first, post second («Р-20»)', () => {
    const GROUPED: TraineePromotion = {
        ...QUESTION,
        choices: [
            { code: 'welder', label: 'Зварник', group_code: 'welder', is_group_default: true },
            { code: 'spot_welder', label: 'Точковий зварник', group_code: 'welder' },
            { code: 'solderer', label: 'Паяльщик', group_code: 'solderer' },
        ],
        groups: [
            { code: 'solderer', label: 'Паяльники', default_code: null },
            { code: 'welder', label: 'Зварники', default_code: 'welder' },
        ],
    };

    it('shows no post field until a group is chosen', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([GROUPED]);
        renderPanel();

        expect(await screen.findByLabelText('Група посади')).toBeInTheDocument();
        expect(screen.queryByLabelText('Нова посада')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Змінити посаду' })).toBeDisabled();
    });

    it('offers the group default as an answer and sends the group alone', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([GROUPED]);
        vi.mocked(staffApi.resolveTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            chosen_spec: 'welder',
            chosen_label: 'Зварник',
        });
        renderPanel();

        await user.selectOptions(await screen.findByLabelText('Група посади'), 'Зварники');
        expect(screen.getByLabelText('Нова посада')).toHaveValue('');
        expect(screen.getByRole('option', { name: 'Типова — Зварник' })).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Змінити посаду' }));
        // The question names the post the default resolves to, not «типова».
        expect(await screen.findByText(/на «Зварник»/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Так, змінити посаду' }));

        await waitFor(() =>
            expect(staffApi.resolveTraineePromotion).toHaveBeenCalledWith(7, {
                chosenGroup: 'welder',
            }),
        );
    });

    it('needs a post in a group that has no default', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([GROUPED]);
        renderPanel();

        await user.selectOptions(await screen.findByLabelText('Група посади'), 'Паяльники');
        expect(screen.getByRole('button', { name: 'Змінити посаду' })).toBeDisabled();

        await user.selectOptions(screen.getByLabelText('Нова посада'), 'Паяльщик');
        expect(screen.getByRole('button', { name: 'Змінити посаду' })).toBeEnabled();
    });
});

/**
 * «Продовжити стажування» at the office door («Э-2») — the same two fields as
 * the tablet's, and the reason required.
 */
describe('TraineePromotionsPanel — the extension', () => {
    it('sends the days and the reason from the row', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([
            { ...QUESTION, extension_default_days: 5 },
        ]);
        vi.mocked(staffApi.extendTraineePromotion).mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            outcome: 'extended',
            chosen_label: 'продовжено на 4 дні',
            extended_days: 4,
        });
        renderPanel();

        await user.click(await screen.findByRole('button', { name: 'Продовжити стажування' }));
        expect(screen.getByLabelText('На скільки робочих днів')).toHaveValue(5);
        expect(screen.getByRole('button', { name: 'Продовжити на 5 днів' })).toBeDisabled();

        const days = screen.getByLabelText('На скільки робочих днів');
        await user.clear(days);
        await user.type(days, '4');
        await user.type(screen.getByLabelText('Причина'), 'Мало практики');
        await user.click(screen.getByRole('button', { name: 'Продовжити на 4 дні' }));

        await waitFor(() =>
            expect(staffApi.extendTraineePromotion).toHaveBeenCalledWith(7, {
                days: 4,
                reason: 'Мало практики',
            }),
        );
        expect(loadData).toHaveBeenCalled();
    });

    it('keeps the fields as typed when the server refuses', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([QUESTION]);
        vi.mocked(staffApi.extendTraineePromotion).mockRejectedValue(
            new Error('Це вже вирішив(ла) Груп Лідер: «Паяльщик»'),
        );
        renderPanel();

        await user.click(await screen.findByRole('button', { name: 'Продовжити стажування' }));
        await user.type(screen.getByLabelText('Причина'), 'Мало практики');
        await user.click(screen.getByRole('button', { name: /Продовжити на/ }));

        expect(await screen.findByText(/Це вже вирішив\(ла\) Груп Лідер/)).toBeInTheDocument();
        expect(screen.getByLabelText('Причина')).toHaveValue('Мало практики');
    });

    it('says «жодного відміченого дня» about a question opened early with none', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([
            { ...QUESTION, qualifying_days: 0 },
        ]);
        renderPanel();

        expect(await screen.findByText(/Жодного відміченого дня на посаді/)).toBeInTheDocument();
    });
});

const RUNNING: StaffMember = {
    ...PERSON,
    trial: {
        days: 3,
        required: 5,
        dates: ['2026-10-13', '2026-10-14', '2026-10-16'],
        since: null,
        extended_on: null,
        reason: null,
        waiting: false,
    },
};

function renderStages(workers: StaffMember[]) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <TraineeStagesPanel workers={workers} loadData={loadData} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

/** «Люди → Стажування» («Э-3», «Э-4»): the stages still running. */
describe('TraineeStagesPanel', () => {
    it('says «день N з M» beside «триває», with the marked dates', () => {
        renderStages([RUNNING]);

        expect(screen.getByText('день 3 з 5').parentElement).toHaveTextContent(
            'триває · день 3 з 5',
        );
        expect(screen.getByText('відмічені 13.10, 14.10, 16.10')).toBeInTheDocument();
    });

    it('names the extension that set the length', () => {
        renderStages([
            {
                ...RUNNING,
                trial: {
                    ...RUNNING.trial!,
                    days: 1,
                    required: 3,
                    dates: ['2026-10-21'],
                    extended_on: '2026-10-20',
                    reason: 'Мало практики',
                },
            },
        ]);

        expect(screen.getByText('день 1 з 3')).toBeInTheDocument();
        expect(
            screen.getByText('відмічені 21.10 · продовжено 20.10.2026: Мало практики'),
        ).toBeInTheDocument();
    });

    it('leaves out a stage that already ended and nobody off a trainee post', () => {
        const { container } = renderStages([
            { ...RUNNING, trial: { ...RUNNING.trial!, waiting: true } },
            { ...PERSON, id: 4, trial: null },
        ]);

        expect(container).toBeEmptyDOMElement();
    });

    it('ends a stage now only with a reason, and sends it', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.endTraineeStage).mockResolvedValue({
            status: 'success',
            promotion_id: 9,
            worker_name: 'Коваль Петро',
            qualifying_days: 3,
        });
        renderStages([RUNNING]);

        await user.click(screen.getByRole('button', { name: 'Завершити стажування зараз' }));
        const submit = screen.getByRole('button', { name: 'Завершити зараз' });
        expect(submit).toBeDisabled();
        expect(screen.getByText(/Вкажіть причину/)).toBeInTheDocument();

        await user.type(screen.getByLabelText('Причина'), 'Готова працювати сама');
        await user.click(submit);

        await waitFor(() =>
            expect(staffApi.endTraineeStage).toHaveBeenCalledWith(3, 'Готова працювати сама'),
        );
        expect(loadData).toHaveBeenCalled();
    });

    it('says «жодного відміченого дня» for a stage with no marked day', () => {
        renderStages([{ ...RUNNING, trial: { ...RUNNING.trial!, days: 0, dates: [] } }]);

        expect(screen.getByText('день 0 з 5')).toBeInTheDocument();
        expect(screen.getByText('жодного відміченого дня')).toBeInTheDocument();
    });
});
