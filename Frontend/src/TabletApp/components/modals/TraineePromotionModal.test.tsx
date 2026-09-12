import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import type { TraineePromotion } from '@/api/foreman.api';
import TraineePromotionModal from './TraineePromotionModal';

const resolveTraineePromotion = vi.fn();
const failTraineePromotion = vi.fn();

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        resolveTraineePromotion: (promotionId: number, chosenSpec: string) =>
            resolveTraineePromotion(promotionId, chosenSpec),
        failTraineePromotion: (promotionId: number) => failTraineePromotion(promotionId),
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
        { code: 'solderer', label: 'Паяльник' },
        { code: 'connector_solderer', label: 'Паяльник конекторів' },
    ],
    ...over,
});

function show(promotions: TraineePromotion[]) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                {/* «Не пройшов стажування» asks for the surname before it
                    archives anybody, and the dialog that asks lives here. */}
                <ConfirmProvider>
                    <TraineePromotionModal promotions={promotions} />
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
        chosen_label: 'Паяльник',
    });
    failTraineePromotion.mockReset();
    failTraineePromotion.mockResolvedValue({
        status: 'success',
        worker_name: 'Коваль Петро',
        outcome: 'failed',
    });
});

/**
 * The one dialog in the product a foreman cannot get out of.
 *
 * The plant has been paying a trainee rate to somebody who stopped being a
 * trainee since the sixth day, so this question outranks whatever the foreman
 * opened the tablet to do. Everything below is about that being true and about
 * it not costing anybody an accidental promotion.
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

        expect(await screen.findByRole('button', { name: 'Паяльник' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Паяльник конекторів' })).toBeInTheDocument();
        // Not «Зварник», not «Бригадир», not anything the screen composed
        // itself: the list is the server's, filtered against the live
        // dictionary and against the posts that hand out authority.
        expect(screen.queryByRole('button', { name: 'Зварник' })).not.toBeInTheDocument();
    });

    it('will not confirm until a post is chosen', async () => {
        show([question()]);

        expect(await screen.findByRole('button', { name: 'Підтвердити посаду' })).toBeDisabled();

        await userEvent.click(screen.getByRole('button', { name: 'Паяльник конекторів' }));

        expect(screen.getByRole('button', { name: 'Підтвердити посаду' })).toBeEnabled();
    });

    /**
     * The other ending («К-N16»). It archives the person on the spot, which is
     * the one answer on this dialog that changes who is on the plant — hence
     * the surname, typed off the sentence above it. The button sits beside an
     * ordinary one on a screen pressed with a work glove on.
     */
    it('archives a failed trainee only after the surname is typed back', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));

        const go = await screen.findByRole('button', { name: 'В архів' });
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

    it('says the person went to the archive rather than reporting a post', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Не пройшов стажування' }));
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'Коваль');
        await userEvent.click(screen.getByRole('button', { name: 'В архів' }));

        expect(await screen.findByText(/в архіві, стажування не пройдено/)).toBeInTheDocument();
    });

    it('still offers the failed answer when the dictionary has no post left', async () => {
        // The case where it is the only answer anybody can give from a tablet.
        show([question({ choices: [] })]);

        expect(await screen.findByRole('button', { name: 'Не пройшов стажування' })).toBeEnabled();
    });

    it('sends the code of the post that was pressed', async () => {
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльник конекторів' }));
        await userEvent.click(screen.getByRole('button', { name: 'Підтвердити посаду' }));

        await waitFor(() => {
            expect(resolveTraineePromotion).toHaveBeenCalledWith(1, 'connector_solderer');
        });
    });

    it('cannot be closed by Escape', async () => {
        show([question()]);
        expect(await screen.findByRole('dialog')).toBeInTheDocument();

        await userEvent.keyboard('{Escape}');

        // Nor by a cross in the header, which `dismissible={false}` does not draw.
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Закрити/ })).not.toBeInTheDocument();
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

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльник' }));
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
                        <TraineePromotionModal promotions={[second]} />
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
            new Error('Це вже вирішив(ла) Бригадир Перший: «Паяльник»'),
        );
        show([question()]);

        await userEvent.click(await screen.findByRole('button', { name: 'Паяльник' }));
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

    it('gives the only way out of this dialog the full width of a phone', async () => {
        show([question()]);

        // Pressed with a work glove, and the one control that ends a dialog
        // Escape and the backdrop cannot.
        expect(await screen.findByRole('button', { name: 'Підтвердити посаду' })).toHaveClass(
            'w-full',
            'sm:w-auto',
        );
    });
});
