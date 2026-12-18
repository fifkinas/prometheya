import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi, type AssistantCandidate, type AssistantCard } from '@/api/assistant.api';
import { ToastProvider } from '@/components/ui';

import AssistantSettingsCard from './AssistantSettingsCard';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: { settings: vi.fn(), saveSettings: vi.fn(), switchModel: vi.fn() },
}));

const CARD: AssistantCard = {
    configured: true,
    settings: {
        monthly_usd_limit: 60,
        questions_per_day: 40,
        hardest_per_day: 10,
        keep_days: 90,
        updated_at: null,
        updated_by: null,
        web_search_enabled: false,
        web_searches_per_day: 30,
    },
    month: {
        questions: 31,
        input_tokens: 0,
        output_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        web_searches: 7,
        cost_usd: 0.54,
    },
    today_searches: 3,
    presets: [
        { id: 'everyday', name: 'Повсякденні задачі', model: 'Sonnet 5.5', answers: 21, usd: 0.42 },
        { id: 'engineering', name: 'Інженерні рішення', model: 'Opus 5.5', answers: 2, usd: 0.12 },
        { id: 'hardest', name: 'Найскладніші задачі', model: 'Fable 5.2', answers: 0, usd: 0 },
    ],
    candidates: [],
};

const NEWER: AssistantCandidate = {
    id: 'claude-opus-6',
    name: 'Opus 6',
    family: 'opus',
    preset: 'engineering',
    preset_name: 'Інженерні рішення',
    current: 'Opus 5.5',
    released_at: '2026-12-18T07:20:00+02:00',
    trial_at: null,
    trial_error: null,
    prices: { input: 4, output: 20, cache_write: 5, cache_read: 0.2 },
};

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <AssistantSettingsCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('AssistantSettingsCard: the presets and the month in dollars («ПМ-3» A9)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.settings).mockResolvedValue(CARD);
    });

    it('draws one row per preset with its model, answers and money, and the month against the limit', async () => {
        renderCard();
        const table = await screen.findByRole('table');
        const rows = within(table).getAllByRole('row');
        expect(rows).toHaveLength(4);
        expect(rows[2]).toHaveTextContent('Інженерні рішення');
        expect(rows[2]).toHaveTextContent('Opus 5.5');
        expect(rows[2]).toHaveTextContent('2');
        expect(rows[2]).toHaveTextContent('$0,12');
        expect(rows[3]).toHaveTextContent('$0');
        expect(screen.getByText(/Цього місяця:/)).toHaveTextContent('Цього місяця: $0,54 з $60.');
        // «ПМ-2e»'s fields are gone with the pickers.
        expect(screen.queryByLabelText('Модель')).toBeNull();
        expect(screen.queryByText(/Ціна за мільйон/)).toBeNull();
    });

    it('saves the limit in dollars, the daily caps and the search switch', async () => {
        vi.mocked(assistantApi.saveSettings).mockResolvedValue(CARD);
        const user = userEvent.setup();
        renderCard();
        const limit = await screen.findByLabelText('Ліміт на місяць, $');
        expect(screen.getByRole('button', { name: 'Зберегти налаштування' })).toBeDisabled();
        await user.clear(limit);
        await user.type(limit, '75,5');
        await user.clear(screen.getByLabelText('Найскладніших задач за день'));
        await user.type(screen.getByLabelText('Найскладніших задач за день'), '4');
        await user.click(screen.getByRole('switch', { name: /Пошук в інтернеті/ }));
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        await waitFor(() =>
            expect(assistantApi.saveSettings).toHaveBeenCalledWith({
                monthly_usd_limit: 75.5,
                questions_per_day: 40,
                hardest_per_day: 4,
                keep_days: 90,
                web_search_enabled: true,
                web_searches_per_day: 30,
            }),
        );
    });

    it('refuses a limit that is not a sum before anything is sent', async () => {
        const user = userEvent.setup();
        renderCard();
        const limit = await screen.findByLabelText('Ліміт на місяць, $');
        await user.clear(limit);
        await user.type(limit, 'шістдесят');
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        expect(await screen.findByRole('alert')).toHaveTextContent(/Ліміт на місяць/);
        expect(assistantApi.saveSettings).not.toHaveBeenCalled();
    });

    it('a refused save says the server sentence', async () => {
        vi.mocked(assistantApi.saveSettings).mockRejectedValue(
            new Error('Ліміт на місяць: від 1 до 100 000 доларів.'),
        );
        const user = userEvent.setup();
        renderCard();
        const limit = await screen.findByLabelText('Ліміт на місяць, $');
        await user.clear(limit);
        await user.type(limit, '0');
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Ліміт на місяць: від 1 до 100 000 доларів.',
        );
    });
});

describe('AssistantSettingsCard: a newer model («ПМ-3d» A4)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.settings).mockResolvedValue({ ...CARD, candidates: [NEWER] });
    });

    it('offers the newer model with the current prices to confirm', async () => {
        renderCard();
        const box = await screen.findByRole('form', { name: 'Вийшла новіша модель: Opus 6' });
        expect(box).toHaveTextContent('вони заповнені з Opus 5.5');
        expect(box).toHaveTextContent('«Інженерні рішення» перейдуть на нову модель');
        expect(within(box).getByLabelText('Вхід')).toHaveValue('4');
        expect(within(box).getByLabelText('Вихід')).toHaveValue('20');
        expect(within(box).getByLabelText('Кеш: читання')).toHaveValue('0,2');
        expect(within(box).getByLabelText('Кеш: запис')).toHaveValue('5');
    });

    it('sends the confirmed prices and says the preset moved', async () => {
        vi.mocked(assistantApi.switchModel).mockResolvedValue({
            status: 'success',
            switched: true,
            message: 'Набір «Інженерні рішення» тепер працює на Opus 6.',
            data: {
                ...CARD,
                presets: CARD.presets.map((row) =>
                    row.id === 'engineering' ? { ...row, model: 'Opus 6' } : row,
                ),
            },
        });
        const user = userEvent.setup();
        renderCard();
        const box = await screen.findByRole('form', { name: 'Вийшла новіша модель: Opus 6' });
        const output = within(box).getByLabelText('Вихід');
        await user.clear(output);
        await user.type(output, '22,5');
        await user.click(within(box).getByRole('button', { name: 'Перевірити і перейти' }));
        await waitFor(() =>
            expect(assistantApi.switchModel).toHaveBeenCalledWith('claude-opus-6', {
                input: 4,
                output: 22.5,
                cache_read: 0.2,
                cache_write: 5,
            }),
        );
        // The card is redrawn from the answer: the row names the new model.
        expect(await screen.findByRole('status')).toHaveTextContent(
            'Набір «Інженерні рішення» тепер працює на Opus 6.',
        );
        expect(screen.getByRole('cell', { name: 'Opus 6' })).toBeInTheDocument();
        expect(
            screen.queryByRole('form', { name: 'Вийшла новіша модель: Opus 6' }),
        ).not.toBeInTheDocument();
    });

    it('a trial that did not answer keeps the preset and says why', async () => {
        vi.mocked(assistantApi.switchModel).mockResolvedValue({
            status: 'success',
            switched: false,
            message: 'Модель не відповіла за 2 хв. Лишається Opus 5.5.',
            data: {
                ...CARD,
                candidates: [
                    { ...NEWER, trial_error: 'Модель не відповіла за 2 хв. Лишається Opus 5.5.' },
                ],
            },
        });
        const user = userEvent.setup();
        renderCard();
        const box = await screen.findByRole('form', { name: 'Вийшла новіша модель: Opus 6' });
        await user.click(within(box).getByRole('button', { name: 'Перевірити і перейти' }));
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Модель не відповіла за 2 хв. Лишається Opus 5.5.',
        );
    });

    it('refuses a price that is not a number before the trial is sent', async () => {
        const user = userEvent.setup();
        renderCard();
        const box = await screen.findByRole('form', { name: 'Вийшла новіша модель: Opus 6' });
        await user.clear(within(box).getByLabelText('Вхід'));
        await user.click(within(box).getByRole('button', { name: 'Перевірити і перейти' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Ціни: числа');
        expect(assistantApi.switchModel).not.toHaveBeenCalled();
    });
});
