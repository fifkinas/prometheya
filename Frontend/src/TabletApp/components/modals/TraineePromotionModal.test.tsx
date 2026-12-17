import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import type { TraineePromotion } from '@/api/foreman.api';
import TraineePromotionModal from './TraineePromotionModal';

const resolveTraineePromotion = vi.fn();
const failTraineePromotion = vi.fn();
const extendTraineePromotion = vi.fn();

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        resolveTraineePromotion: (promotionId: number, answer: unknown) =>
            resolveTraineePromotion(promotionId, answer),
        failTraineePromotion: (promotionId: number) => failTraineePromotion(promotionId),
        extendTraineePromotion: (promotionId: number, extension: unknown) =>
            extendTraineePromotion(promotionId, extension),
    },
}));

const question = (over: Partial<TraineePromotion> = {}): TraineePromotion => ({
    id: 1,
    worker_id: 42,
    worker_name: 'Коваль Петро',
    spec_code: 'Стажер паяльщик',
    spec_label: 'Стажер паяльщик',
    qualifying_days: 5,
    ended_on: '2026-08-20',
    choices: [
        { code: 'solderer', label: 'Паяльщик' },
        { code: 'connector_solderer', label: 'Паяльщик конекторів' },
    ],
    ...over,
});

function show(promotions: TraineePromotion[], onSnooze: () => void = vi.fn()) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                {/* «Не пройшов стажування» asks for the surname before it takes
                    anybody off the floor, and the dialog that asks lives here. */}
                <ConfirmProvider>
                    <TraineePromotionModal promotions={promotions} onSnooze={onSnooze} />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    resolveTraineePromotion.mockReset();
    resolveTraineePromotion.mockResolvedValue({
        status: 'success',
        worker_name: 'Коваль Петро',
        chosen_spec: 'solderer',
        chosen_label: 'Паяльщик',
    });
    failTraineePromotion.mockReset();
    failTraineePromotion.mockResolvedValue({
        status: 'success',
        worker_name: 'Коваль Петро',
        outcome: 'failed',
    });
});

/**
 * The trial question, put to «Груп лідер» and «Керівник зміни» («Р-17»).
 *
 * The plant has been paying a trainee rate to somebody who stopped being a
 * trainee since the sixth day, so this question stands over whatever the lead
 * opened the tablet to do — closable, and back in an hour. Everything below is
 * about that being true and about it not costing anybody an accidental
 * promotion.
 */
describe('TraineePromotionModal', () => {
    it('names the person, the post and the day the period ran out', async () => {
        show([question()]);

        expect(await screen.findByText('Коваль Петро')).toBeInTheDocument();
        expect(screen.getByText(/5 робочих днів на посаді «Стажер паяльщик»/)).toBeInTheDocument();
        expect(screen.getByText(/20\.08\.2026/)).toBeInTheDocument();
    });

    it('offers only the posts the server said it would accept', async () => {
        show([question()]);

        expect(await screen.findByRole('button', { name: 'Паяльщик' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Паяльщик конекторів' })).toBeInTheDocument();
        // Not «Зварник», not «Бригадир», not anything the screen composed
        // itself: the list is the server's, filtered against the live
        // dictionary and against the posts that hand out authority.
        expect(screen.queryByRole('button', { name: 'Зварник' })).not.toBeInTheDocument();
    });

    it('will not confirm until a post is chosen', async () => {
        show([question()]);

        expect(await screen.findByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();

        await userEvent.click(screen.getByRole('button', { name: 'Паяльщик конекторів' }));

        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeEnabled();
    });

    /**
     * The other ending («К-N16»). It takes the person off the floor on the
     * spot, which is the one answer on this dialog that changes who is on the
     * plant — hence the surname, typed off the sentence above it. The button
     * sits beside an ordinary one on a screen pressed with a work glove on.
     */
    it('ends a trial only after the surname is typed back', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));

        const go = await screen.findByRole('button', { name: 'Так, зняти з роботи' });
        expect(go).toBeDisabled();
        expect(failTraineePromotion).not.toHaveBeenCalled();

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити, введіть «Коваль»/), 'Коваль');
        expect(go).toBeEnabled();

        await userEvent.click(go);

        await waitFor(() => {
            expect(failTraineePromotion).toHaveBeenCalledWith(1);
        });
        // Not the promotion route: the person did not get a post.
        expect(resolveTraineePromotion).not.toHaveBeenCalled();
    });

    /**
     * The word «архів» is not written about these people anywhere («К-N16b»,
     * owner 12.09.2026) — not in the dialog, not in what it says afterwards.
     * They have a list of their own, and the sentence names it.
     */
    it('names the list the person went to, and never calls it an archive', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));
        expect(screen.getByText(/Не пройшли стажування/)).toBeInTheDocument();
        expect(screen.queryByText(/архів/i)).not.toBeInTheDocument();

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Коваль');
        await userEvent.click(screen.getByRole('button', { name: 'Так, зняти з роботи' }));

        expect(await screen.findByText(/стажування не пройдено/)).toBeInTheDocument();
        expect(screen.queryByText(/в архіві/)).not.toBeInTheDocument();
    });

    it('still offers the failed answer when the dictionary has no post left', async () => {
        // The case where it is the only answer anybody can give from a tablet.
        show([question({ choices: [] })]);

        expect(await screen.findByRole('button', { name: 'Не пройшов стажування' })).toBeEnabled();
    });

    it('sends the code of the post that was pressed', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльщик конекторів' }));
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));

        await waitFor(() => {
            expect(resolveTraineePromotion).toHaveBeenCalledWith(1, {
                chosenSpec: 'connector_solderer',
            });
        });
    });

    it('counts the questions so the foreman can see the end of them', async () => {
        show([question(), question({ id: 2, worker_name: 'Друга Людина' })]);

        expect(await screen.findByText(/Питання 1 з 2/)).toBeInTheDocument();
    });

    it('says nothing about counting when there is only one', async () => {
        show([question()]);

        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(screen.queryByText(/Питання/)).not.toBeInTheDocument();
    });

    it('opens the next question with nothing selected', async () => {
        const first = question();
        const second = question({ id: 2, worker_name: 'Друга Людина' });
        const { rerender } = show([first, second]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльщик' }));
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));
        await waitFor(() => expect(resolveTraineePromotion).toHaveBeenCalled());

        // The poll answers, the resolved row is gone, and the second question
        // takes its place — with the first one's answer NOT carried over. That
        // would be one tap from promoting somebody into a trade nobody picked.
        const client = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        rerender(
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>
                        <TraineePromotionModal promotions={[second]} onSnooze={vi.fn()} />
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );

        expect(await screen.findByText('Друга Людина')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();
        // And the counter has moved on rather than restarting.
        expect(screen.getByText(/Питання 2 з 2/)).toBeInTheDocument();
    });

    it('says what went wrong when somebody else answered first', async () => {
        resolveTraineePromotion.mockRejectedValue(
            new Error('Це вже вирішив(ла) Бригадир Перший: «Паяльщик»'),
        );
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльщик' }));
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));

        expect(await screen.findByText(/Бригадир Перший/)).toBeInTheDocument();
    });

    it('says so plainly when the dictionary left nothing to choose', async () => {
        show([question({ choices: [] })]);

        expect(await screen.findByText(/немає жодної придатної посади/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();
    });
});

/**
 * The cross («Р-17», owner 20.09.2026): «крестик, и через час снова».
 *
 * The undismissable dialog of 03.09.2026 is withdrawn: the two people the
 * question is put to may close it, and it comes back an hour later. The hour
 * itself is `useTraineeSnooze`'s; the dialog only has to hand the close over,
 * whichever way the person closes it, and say what the cross does.
 */
describe('TraineePromotionModal — closed for an hour', () => {
    it('names what the cross does', async () => {
        show([question()]);

        expect(
            await screen.findByRole('button', { name: 'Пізніше, через годину' }),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Можна закрити хрестиком - питання повернеться через годину.'),
        ).toBeInTheDocument();
    });

    it('hands the close over and answers nothing', async () => {
        const onSnooze = vi.fn();
        show([question()], onSnooze);

        await userEvent.click(await screen.findByRole('button', { name: 'Пізніше, через годину' }));

        expect(onSnooze).toHaveBeenCalledTimes(1);
        // Left, not answered: the row is still the server's to close.
        expect(failTraineePromotion).not.toHaveBeenCalled();
        expect(resolveTraineePromotion).not.toHaveBeenCalled();
    });

    it('reads Escape as the same close', async () => {
        const onSnooze = vi.fn();
        show([question()], onSnooze);
        expect(await screen.findByRole('dialog')).toBeInTheDocument();

        await userEvent.keyboard('{Escape}');

        expect(onSnooze).toHaveBeenCalledTimes(1);
    });

    it('always offers both answers to the people it is put to', async () => {
        show([question()]);

        expect(
            await screen.findByRole('button', { name: 'Не пройшов стажування' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeInTheDocument();
        // The «brigadier or above» line of 12.09.2026 described a dialog shown
        // to seniors; nobody who sees this one now lacks the right.
        expect(screen.queryByText(/може бригадир або вище/)).not.toBeInTheDocument();
    });
});

/**
 * «Та панель тоже не красиво реализована и не адаптирована под телефон» — the
 * owner, 29.08.2026. Batch «Д10».
 *
 * The content here was already three lines and a short list of posts; the
 * dialog was wearing the width of a report. Most of the gain came from the
 * `Modal` primitive's own padding (see Modal.test.tsx), and these two hold the
 * part that belongs to this prompt.
 */
describe('TraineePromotionModal is sized for the question it asks', () => {
    it('takes the narrow frame rather than the width of a report', async () => {
        show([question()]);

        // 672px for one name and two posts left the choices floating in the
        // middle of a tablet with nothing beside them.
        expect(await screen.findByRole('dialog')).toHaveClass('max-w-sm');
    });

    it('gives the answer the full width of a phone', async () => {
        show([question()]);

        // Pressed with a work glove.
        expect(await screen.findByRole('button', { name: 'Підтвердити посаду' })).toHaveClass(
            'w-full',
            'sm:w-auto',
        );
    });
});

/**
 * «Р-20», owner 20.09.2026: the end of a trial is picked group first, post
 * second. The group is required; the post may be left empty, and then the
 * trial ends on the group's «типова посада» — the server names it only when
 * that post is itself on this trial's offer.
 */
describe('TraineePromotionModal — group first, post second («Р-20»)', () => {
    const grouped = (): TraineePromotion =>
        question({
            choices: [
                { code: 'welder', label: 'Зварник', group_code: 'welder', is_group_default: true },
                { code: 'spot_welder', label: 'Точковий зварник', group_code: 'welder' },
                { code: 'solderer', label: 'Паяльщик', group_code: 'solderer' },
            ],
            groups: [
                { code: 'solderer', label: 'Паяльщики', default_code: null },
                { code: 'welder', label: 'Зварники', default_code: 'welder' },
            ],
        });

    it('asks for the group before any post', async () => {
        show([grouped()]);

        expect(await screen.findByRole('button', { name: 'Зварники' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Точковий зварник' })).not.toBeInTheDocument();
        expect(screen.getByText('Оберіть групу, потім - посаду в ній.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();
    });

    it('ends on the group default when no post is picked', async () => {
        show([grouped()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Зварники' }));

        expect(screen.getByText(/буде «Зварник» - типова посада групи/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));

        await waitFor(() => {
            expect(resolveTraineePromotion).toHaveBeenCalledWith(1, { chosenGroup: 'welder' });
        });
    });

    it('sends the post picked inside the group together with the group', async () => {
        show([grouped()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Зварники' }));
        await userEvent.click(screen.getByRole('button', { name: 'Точковий зварник' }));
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));

        await waitFor(() => {
            expect(resolveTraineePromotion).toHaveBeenCalledWith(1, {
                chosenSpec: 'spot_welder',
                chosenGroup: 'welder',
            });
        });
    });

    it('waits for a post in a group that has no default', async () => {
        show([grouped()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльщики' }));

        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();
        expect(screen.getByText(/типової посади в цій групі немає/)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Паяльщик' }));
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeEnabled();
    });

    it('drops the post picked in one group when another group is pressed', async () => {
        show([grouped()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Зварники' }));
        await userEvent.click(screen.getByRole('button', { name: 'Точковий зварник' }));
        await userEvent.click(screen.getByRole('button', { name: 'Паяльщики' }));

        // A welder's post riding along into the solderers' group would be one
        // tap from a promotion nobody picked.
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();
    });
});

/**
 * The third answer, «Продовжити стажування» («Э-2»): by how many marked days
 * (1…30, starting at the post's own number) and why (required, ≤ 120).
 */
describe('TraineePromotionModal — the extension', () => {
    beforeEach(() => {
        extendTraineePromotion.mockReset();
        extendTraineePromotion.mockResolvedValue({
            status: 'success',
            worker_name: 'Коваль Петро',
            outcome: 'extended',
            chosen_label: 'продовжено на 3 дні',
            extended_days: 3,
        });
    });

    it('is a third button beside the other two', async () => {
        show([question()]);

        expect(await screen.findByRole('button', { name: 'Продовжити стажування' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Не пройшов стажування' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeInTheDocument();
    });

    it("opens the days at the post's own number and holds the button until a reason is typed", async () => {
        const user = userEvent.setup();
        show([question({ extension_default_days: 7 })]);

        await user.click(await screen.findByRole('button', { name: 'Продовжити стажування' }));

        expect(screen.getByLabelText('На скільки робочих днів')).toHaveValue(7);
        const submit = screen.getByRole('button', { name: 'Продовжити на 7 днів' });
        expect(submit).toBeDisabled();
        expect(screen.getByText(/Вкажіть причину/)).toBeInTheDocument();
        expect(extendTraineePromotion).not.toHaveBeenCalled();
    });

    it('sends the days and the reason and drops the question once answered', async () => {
        const user = userEvent.setup();
        show([question()]);

        await user.click(await screen.findByRole('button', { name: 'Продовжити стажування' }));
        const days = screen.getByLabelText('На скільки робочих днів');
        await user.clear(days);
        await user.type(days, '3');
        await user.type(screen.getByLabelText('Причина'), 'Ще не паяє сам');
        await user.click(screen.getByRole('button', { name: 'Продовжити на 3 дні' }));

        await waitFor(() =>
            expect(extendTraineePromotion).toHaveBeenCalledWith(1, {
                days: 3,
                reason: 'Ще не паяє сам',
            }),
        );
        expect(await screen.findByText(/стажування продовжено на 3 дні/)).toBeInTheDocument();
    });

    it('refuses a number past thirty in words, before anything is sent', async () => {
        const user = userEvent.setup();
        show([question()]);

        await user.click(await screen.findByRole('button', { name: 'Продовжити стажування' }));
        const days = screen.getByLabelText('На скільки робочих днів');
        await user.clear(days);
        await user.type(days, '31');
        await user.type(screen.getByLabelText('Причина'), 'Довго');

        expect(screen.getByText(/ціле число від 1 до 30/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Продовжити стажування' })).toBeDisabled();
    });

    it('says «жодного відміченого дня» about a question opened early with none', async () => {
        show([question({ qualifying_days: 0 })]);

        expect(
            await screen.findByText(/Жодного відміченого дня на посаді «Стажер паяльщик»/),
        ).toBeInTheDocument();
    });
});
