import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { assistantApi, type AssistantCard } from '@/api/assistant.api';
import { ToastProvider } from '@/components/ui';

import AssistantSettingsCard, { MIXED_MODELS } from './AssistantSettingsCard';

vi.mock('@/api/assistant.api', () => ({
    assistantApi: { settings: vi.fn(), saveSettings: vi.fn() },
}));

const CARD: AssistantCard = {
    configured: true,
    settings: {
        model: 'claude-sonnet-5-5',
        questions_per_day: 40,
        monthly_token_budget: 2_000_000,
        keep_days: 90,
        price_per_million: null,
        updated_at: null,
        updated_by: null,
        web_search_enabled: false,
        web_searches_per_day: 30,
        price_per_thousand_searches: null,
        public_models: [],
        public_max_effort: 'medium',
    },
    month: {
        questions: 12,
        input_tokens: 0,
        output_tokens: 0,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        billed_tokens: 50_000,
        web_searches: 7,
    },
    today_searches: 3,
    money: null,
    mixed_models: false,
    table: {
        models: [
            { id: 'claude-sonnet-5-5', name: 'Sonnet 5.5' },
            { id: 'claude-opus-5-5', name: 'Opus 5.5' },
            { id: 'claude-fable-5-2', name: 'Fable 5.2' },
        ],
        levels: [
            { id: 'low', name: 'Низький' },
            { id: 'medium', name: 'Середній' },
            { id: 'high', name: 'Високий' },
            { id: 'xhigh', name: 'Дуже високий' },
            { id: 'max', name: 'Максимальний' },
        ],
    },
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

describe('AssistantSettingsCard: the internet search («ПМ-2b», P-195.5)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.settings).mockResolvedValue(CARD);
    });

    it("shows today's and the month's searches and how many web answers the budget carries", async () => {
        renderCard();
        expect(await screen.findByText(/Пошуків в інтернеті сьогодні/)).toBeInTheDocument();
        expect(screen.getByText('3')).toBeInTheDocument();
        expect(screen.getByText('7')).toBeInTheDocument();
        // 2 000 000 / 40 000 = 50 answers.
        expect(screen.getByText(/вистачить приблизно на 50 таких відповідей/)).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Пошук в інтернеті/ })).not.toBeChecked();
        expect(screen.getByRole('button', { name: 'Зберегти налаштування' })).toBeDisabled();
    });

    it('the switch alone makes the card saveable, and the save carries the three fields', async () => {
        vi.mocked(assistantApi.saveSettings).mockResolvedValue({
            ...CARD,
            settings: { ...CARD.settings, web_search_enabled: true },
        });
        const user = userEvent.setup();
        renderCard();
        await user.click(await screen.findByRole('switch', { name: /Пошук в інтернеті/ }));
        await user.type(screen.getByLabelText('Ціна за 1000 пошуків'), '10');
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        await waitFor(() => expect(assistantApi.saveSettings).toHaveBeenCalledTimes(1));
        expect(vi.mocked(assistantApi.saveSettings).mock.calls[0]?.[0]).toMatchObject({
            web_search_enabled: true,
            web_searches_per_day: 30,
            price_per_thousand_searches: 10,
            price_per_million: null,
        });
    });

    it('refuses a search price that is not a positive number before anything is sent', async () => {
        const user = userEvent.setup();
        renderCard();
        await user.type(await screen.findByLabelText('Ціна за 1000 пошуків'), '0');
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Ціна: додатне число');
        expect(assistantApi.saveSettings).not.toHaveBeenCalled();
    });
});

describe('AssistantSettingsCard: models and levels («ПМ-2e», P-198 D2)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(assistantApi.settings).mockResolvedValue(CARD);
        vi.mocked(assistantApi.saveSettings).mockResolvedValue(CARD);
    });

    it('offers the table as «Модель» and keeps the card model ticked for everybody', async () => {
        renderCard();
        const model = await screen.findByLabelText('Модель');
        expect(model).toHaveValue('claude-sonnet-5-5');
        expect(screen.queryByRole('option', { name: /Haiku/ })).toBeNull();
        const own = screen.getByRole('checkbox', { name: 'Sonnet 5.5' });
        expect(own).toBeChecked();
        expect(own).toBeDisabled();
        expect(screen.getByRole('checkbox', { name: 'Opus 5.5' })).not.toBeChecked();
        expect(screen.getByLabelText('Найвищий рівень для всіх')).toHaveValue('medium');
    });

    it('a tick alone makes the card saveable; the save carries both fields', async () => {
        const user = userEvent.setup();
        renderCard();
        await user.click(await screen.findByRole('checkbox', { name: 'Fable 5.2' }));
        await user.selectOptions(screen.getByLabelText('Найвищий рівень для всіх'), 'high');
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        await waitFor(() => expect(assistantApi.saveSettings).toHaveBeenCalledTimes(1));
        expect(vi.mocked(assistantApi.saveSettings).mock.calls[0]?.[0]).toMatchObject({
            model: 'claude-sonnet-5-5',
            public_models: ['claude-fable-5-2'],
            public_max_effort: 'high',
        });
    });

    it('a new card model is sent and leaves the others list', async () => {
        vi.mocked(assistantApi.settings).mockResolvedValue({
            ...CARD,
            settings: { ...CARD.settings, public_models: ['claude-opus-5-5'] },
        });
        const user = userEvent.setup();
        renderCard();
        await user.selectOptions(await screen.findByLabelText('Модель'), 'claude-opus-5-5');
        expect(screen.getByRole('checkbox', { name: 'Opus 5.5' })).toBeDisabled();
        expect(screen.getByRole('checkbox', { name: 'Sonnet 5.5' })).not.toBeChecked();
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));
        await waitFor(() => expect(assistantApi.saveSettings).toHaveBeenCalledTimes(1));
        expect(vi.mocked(assistantApi.saveSettings).mock.calls[0]?.[0]).toMatchObject({
            model: 'claude-opus-5-5',
            public_models: [],
        });
    });

    it('a month of several models says where to read the sum instead of the money', async () => {
        vi.mocked(assistantApi.settings).mockResolvedValue({
            ...CARD,
            settings: { ...CARD.settings, price_per_million: 3 },
            money: null,
            mixed_models: true,
        });
        renderCard();
        expect(await screen.findByText(new RegExp(MIXED_MODELS))).toBeInTheDocument();
        expect(screen.queryByText(/у валюті вказаної ціни/)).toBeNull();
    });

    it('one model all month keeps the money line', async () => {
        vi.mocked(assistantApi.settings).mockResolvedValue({
            ...CARD,
            settings: { ...CARD.settings, price_per_million: 3 },
            money: 0.15,
        });
        renderCard();
        expect(await screen.findByText(/у валюті вказаної ціни/)).toBeInTheDocument();
        expect(screen.getByText('0,15')).toBeInTheDocument();
        expect(screen.queryByText(new RegExp(MIXED_MODELS))).toBeNull();
    });
});
