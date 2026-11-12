import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { catalogApi, type LaggingModels, type LayerLabel, type PlantRule } from '@/api/catalog.api';
import { ApiError } from '@/api/client';
import { ToastProvider } from '@/components/ui';
import PartNamesCard from './PartNamesCard';
import { laggingLine, NO_RULES, refreshedLine } from './partNamesWords';

vi.mock('@/api/catalog.api', async (importOriginal) => {
    const original = await importOriginal<typeof import('@/api/catalog.api')>();
    return {
        ...original,
        catalogApi: {
            getLayerLabels: vi.fn(),
            putLayerLabel: vi.fn(),
            getPlantRules: vi.fn(),
            retirePlantRule: vi.fn(),
            getLaggingModels: vi.fn(),
            refreshModel: vi.fn(),
        },
    };
});

const DEFAULTS: [string, string][] = [
    ['cells', 'Комірки 21700'],
    ['weld_strip', 'Нікелева стрічка'],
    ['balancer', 'Балансир'],
    ['holder', 'Холдер'],
    ['power', 'Силовий провід'],
    ['insulation', 'Ізоляційні кільця'],
    ['solder', 'Точки пайки'],
    ['shell', 'Корпус'],
    ['other', 'Інше'],
];

const labels = (over: Partial<Record<string, string>> = {}): LayerLabel[] =>
    DEFAULTS.map(([code, label]) => ({
        code,
        label_uk: over[code] ?? label,
        default_uk: label,
        updated_by_name: over[code] ? 'Тест Директор' : null,
        updated_at: over[code] ? '2026-11-12T10:05:00+00:00' : null,
    }));

const rule = (over: Partial<PlantRule>): PlantRule => ({
    id: 1,
    match_kind: 'name',
    match_key: 'bracket 4',
    layer_code: 'holder',
    name_uk: 'Кронштейн',
    state: 'live',
    created_by_name: 'Тест Директор',
    created_at: '2026-11-11T09:00:00+00:00',
    retired_at: null,
    retired_by_name: null,
    ...over,
});

const NOTHING_LAGS: LaggingModels = { count: 0, examined: 3, cut: false, cards: [] };

const TWO_LAG: LaggingModels = {
    count: 2,
    examined: 3,
    cut: false,
    cards: [
        { battery_id: 7, name: 'PRO-6S3P', v: 'aaaa', updated_at: null },
        { battery_id: 9, name: 'PRO-3S4P', v: 'bbbb', updated_at: null },
    ],
};

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <PartNamesCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(catalogApi.getLayerLabels).mockResolvedValue(labels());
    vi.mocked(catalogApi.getPlantRules).mockResolvedValue([]);
    vi.mocked(catalogApi.getLaggingModels).mockResolvedValue(NOTHING_LAGS);
    vi.mocked(catalogApi.putLayerLabel).mockResolvedValue({});
    vi.mocked(catalogApi.retirePlantRule).mockResolvedValue({});
});

const rowOf = (text: string) => screen.getByText(text).closest('li') as HTMLElement;

describe('«Підписи шарів» («Р-25g-d»)', () => {
    it('lists the nine layers, who renamed one and its default', async () => {
        vi.mocked(catalogApi.getLayerLabels).mockResolvedValue(labels({ holder: 'Рамка' }));
        renderCard();
        await screen.findByText('Рамка');
        expect(screen.getAllByRole('button', { name: 'Перейменувати' })).toHaveLength(9);
        const holder = rowOf('Рамка');
        expect(within(holder).getByText(/типова: Холдер/)).toBeInTheDocument();
        expect(within(holder).getByText(/змінив Тест Директор/)).toBeInTheDocument();
        expect(within(rowOf('Балансир')).getByText(/ніхто не змінював/)).toBeInTheDocument();
    });

    it('saves a rename on Enter and asks the lagging count again', async () => {
        const user = userEvent.setup();
        renderCard();
        await screen.findByText('Холдер');
        await user.click(within(rowOf('Холдер')).getByRole('button', { name: 'Перейменувати' }));
        const field = screen.getByRole('textbox', { name: 'Новий підпис шару «Холдер»' });
        await user.clear(field);
        await user.type(field, 'Рамка{Enter}');

        expect(catalogApi.putLayerLabel).toHaveBeenCalledWith('holder', 'Рамка');
        await waitFor(() => expect(catalogApi.getLaggingModels).toHaveBeenCalledTimes(2));
        await waitFor(() =>
            expect(
                screen.queryByRole('textbox', { name: 'Новий підпис шару «Холдер»' }),
            ).not.toBeInTheDocument(),
        );
    });

    it('cancels on Esc and sends nothing', async () => {
        const user = userEvent.setup();
        renderCard();
        await screen.findByText('Холдер');
        await user.click(within(rowOf('Холдер')).getByRole('button', { name: 'Перейменувати' }));
        const field = screen.getByRole('textbox', { name: 'Новий підпис шару «Холдер»' });
        await user.type(field, ' нова{Escape}');

        expect(catalogApi.putLayerLabel).not.toHaveBeenCalled();
        expect(field).not.toBeInTheDocument();
        expect(screen.getByText('Холдер')).toBeInTheDocument();
    });

    it("keeps the typed text and puts the server's refusal under the field", async () => {
        const sentence = 'Підпис містить російську літеру «ы» — напишіть українською';
        vi.mocked(catalogApi.putLayerLabel).mockRejectedValue(
            new ApiError(422, { detail: sentence }),
        );
        const user = userEvent.setup();
        renderCard();
        await screen.findByText('Холдер');
        await user.click(within(rowOf('Холдер')).getByRole('button', { name: 'Перейменувати' }));
        const field = screen.getByRole('textbox', { name: 'Новий підпис шару «Холдер»' });
        await user.clear(field);
        await user.type(field, 'Рамкы{Enter}');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(field).toHaveValue('Рамкы');
    });

    it('returns a renamed layer to its default by sending null', async () => {
        vi.mocked(catalogApi.getLayerLabels).mockResolvedValue(labels({ holder: 'Рамка' }));
        const user = userEvent.setup();
        renderCard();
        await screen.findByText('Рамка');
        expect(screen.getAllByRole('button', { name: 'Повернути типову назву' })).toHaveLength(1);
        await user.click(screen.getByRole('button', { name: 'Повернути типову назву' }));
        expect(catalogApi.putLayerLabel).toHaveBeenCalledWith('holder', null);
    });
});

describe('«Правила заводу» («Р-25g-d»)', () => {
    it('says how rules appear when there are none', async () => {
        renderCard();
        expect(await screen.findByText(NO_RULES)).toBeInTheDocument();
    });

    it('lists the rules in force with who and when, and folds the withdrawn ones', async () => {
        vi.mocked(catalogApi.getPlantRules).mockResolvedValue([
            rule({ id: 2, match_key: 'strip 3p', name_uk: 'Перемичка', layer_code: null }),
            rule({
                id: 1,
                retired_at: '2026-11-12T08:00:00+00:00',
                retired_by_name: 'Тест Майстер',
            }),
        ]);
        const user = userEvent.setup();
        renderCard();
        const live = (await screen.findByText('strip 3p')).closest('li') as HTMLElement;
        expect(within(live).getByText(/«Перемичка»/)).toBeInTheDocument();
        expect(within(live).getByText(/Тест Директор/)).toBeInTheDocument();
        expect(screen.queryByText('bracket 4')).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Зняті правила (1)' }));
        const gone = screen.getByText('bracket 4').closest('li') as HTMLElement;
        expect(within(gone).getByText(/знято: Тест Майстер/)).toBeInTheDocument();
        expect(within(gone).getByText(/шар «Холдер»/)).toBeInTheDocument();
        expect(within(gone).queryByRole('button')).not.toBeInTheDocument();
    });

    it('withdraws a rule without asking, then reads the rules and the lagging count again', async () => {
        vi.mocked(catalogApi.getPlantRules).mockResolvedValue([rule({ id: 4 })]);
        const user = userEvent.setup();
        renderCard();
        await screen.findByText('bracket 4');
        await user.click(screen.getByRole('button', { name: 'Зняти правило' }));

        expect(catalogApi.retirePlantRule).toHaveBeenCalledWith(4);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        await waitFor(() => expect(catalogApi.getPlantRules).toHaveBeenCalledTimes(2));
        await waitFor(() => expect(catalogApi.getLaggingModels).toHaveBeenCalledTimes(2));
    });

    it('says the list was cut at 200', async () => {
        vi.mocked(catalogApi.getPlantRules).mockResolvedValue(
            Array.from({ length: 200 }, (_, index) =>
                rule({ id: index + 1, match_key: `part ${index + 1}` }),
            ),
        );
        renderCard();
        expect(await screen.findByText('Показано останні 200')).toBeInTheDocument();
        expect(catalogApi.getPlantRules).toHaveBeenCalledWith(200);
    });
});

describe('the models that lag behind the rules («Р-25g-d»)', () => {
    it('draws no line when nothing lags', async () => {
        renderCard();
        await screen.findByText('Холдер');
        await waitFor(() => expect(catalogApi.getLaggingModels).toHaveBeenCalled());
        expect(screen.queryByRole('button', { name: 'Оновити всі' })).not.toBeInTheDocument();
        expect(screen.queryByText(/показують на столах/)).not.toBeInTheDocument();
    });

    it('words the count in Ukrainian', () => {
        expect(laggingLine(1)).toBe('1 модель показує на столах старі назви, підписи або вигляди');
        expect(laggingLine(3)).toBe(
            '3 моделі показують на столах старі назви, підписи або вигляди',
        );
        expect(laggingLine(11)).toBe(
            '11 моделей показують на столах старі назви, підписи або вигляди',
        );
    });

    it('refreshes card by card, counts what went through and names the refusal', async () => {
        vi.mocked(catalogApi.getLaggingModels).mockResolvedValue(TWO_LAG);
        const refusal =
            'Модель змінили, поки ви налаштовували (Тест Директор о 10:05). Оновіть сторінку — ваші чернетки збережено';
        vi.mocked(catalogApi.refreshModel)
            .mockResolvedValueOnce({ v: 'cccc', changed: true, thumb_reset: false })
            .mockRejectedValueOnce(new ApiError(409, { detail: refusal }));
        const user = userEvent.setup();
        renderCard();
        expect(await screen.findByText(laggingLine(2))).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Оновити всі' }));

        expect(await screen.findByText(refreshedLine(1, 2))).toBeInTheDocument();
        expect(screen.getByText(`«PRO-3S4P»: ${refusal}`)).toBeInTheDocument();
        expect(catalogApi.refreshModel).toHaveBeenNthCalledWith(1, 7, 'aaaa');
        expect(catalogApi.refreshModel).toHaveBeenNthCalledWith(2, 9, 'bbbb');
        await waitFor(() => expect(catalogApi.getLaggingModels).toHaveBeenCalledTimes(2));
    });

    it('says when the check was cut', async () => {
        vi.mocked(catalogApi.getLaggingModels).mockResolvedValue({
            ...TWO_LAG,
            examined: 200,
            cut: true,
        });
        renderCard();
        expect(
            await screen.findByText(/Перевірено 200 найдавніше змінених моделей/),
        ).toBeInTheDocument();
    });
});
