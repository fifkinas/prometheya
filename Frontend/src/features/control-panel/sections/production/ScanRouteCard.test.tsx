import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    FULL_SCAN_ROUTE,
    ProductionSettingsSchema,
    productionApi,
    type ProductionSettings,
    type ScanRoute,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import ScanRouteCard from './ScanRouteCard';
import { lastStageWord, routeWords } from './scanRouteWords';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getSettings: vi.fn(),
            setRoute: vi.fn(),
        },
    };
});

const getSettings = vi.mocked(productionApi.getSettings);
const setRoute = vi.mocked(productionApi.setRoute);

const ASSEMBLY_AND_VTK: ScanRoute = {
    assembly: true,
    welding: false,
    soldering: false,
    testing: true,
    packing: false,
};

const NOTHING: ScanRoute = {
    assembly: false,
    welding: false,
    soldering: false,
    testing: false,
    packing: false,
};

const settings = (route: ScanRoute, ordersInWork = 3): ProductionSettings => ({
    current_battery: null,
    route,
    ready_stage: route.testing ? 'ready' : 'assembled',
    orders_in_work: ordersInWork,
});

function renderCard(canEdit = true) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<ScanRouteCard canEdit={canEdit} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    getSettings.mockResolvedValue(settings(FULL_SCAN_ROUTE));
});

describe('scan route words', () => {
    it('joins the ticked stages in the line order and names the last one', () => {
        expect(routeWords(FULL_SCAN_ROUTE)).toBe('Збірка · Зварювання · Паяння · ВТК');
        expect(routeWords(ASSEMBLY_AND_VTK)).toBe('Збірка · ВТК');
        expect(lastStageWord({ ...ASSEMBLY_AND_VTK, testing: false })).toBe('Збірка');
        expect(lastStageWord(NOTHING)).toBeNull();
    });

    it('puts packing after «ВТК» and names it last once ticked («ЗВ-3»)', () => {
        const five = { ...FULL_SCAN_ROUTE, packing: true };
        expect(routeWords(five)).toBe('Збірка · Зварювання · Паяння · ВТК · Пакування');
        expect(lastStageWord(five)).toBe('Пакування');
        expect(lastStageWord({ ...NOTHING, packing: true })).toBe('Пакування');
    });

    it('reads an older server without the fields as the full route', () => {
        const parsed = ProductionSettingsSchema.parse({ current_battery: null });
        expect(parsed.route).toBeUndefined();
        expect(parsed.route ?? FULL_SCAN_ROUTE).toEqual(FULL_SCAN_ROUTE);
        expect(parsed.orders_in_work ?? 0).toBe(0);
    });

    it('reads a four-tick route from an older server with packing unticked', () => {
        const parsed = ProductionSettingsSchema.parse({
            current_battery: null,
            route: { assembly: true, welding: true, soldering: true, testing: true },
        });
        expect(parsed.route).toEqual(FULL_SCAN_ROUTE);
    });
});

describe('ScanRouteCard', () => {
    it('shows the saved set, the live line, and no save button until the set changes', async () => {
        getSettings.mockResolvedValue(settings(ASSEMBLY_AND_VTK));
        renderCard();

        expect(await screen.findByRole('checkbox', { name: 'Збірка' })).toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Зварювання' })).not.toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'ВТК' })).toBeChecked();
        expect(
            screen.getByText(
                'Замовлення готове, коли всі вироби пройшли етап «ВТК». Етапи без позначки можна сканувати, але їх ніхто не вимагає.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зберегти етапи' })).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('checkbox', { name: 'ВТК' }));
        expect(
            screen.getByText(/Замовлення готове, коли всі вироби пройшли етап «Збірка»\./),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти етапи' })).toBeEnabled();
    });

    it('disables the save with its reason when nothing is ticked', async () => {
        getSettings.mockResolvedValue(settings({ ...NOTHING, assembly: true }));
        renderCard();

        await userEvent.click(await screen.findByRole('checkbox', { name: 'Збірка' }));
        expect(screen.getByText('Потрібен хоча б один етап')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти етапи' })).toBeDisabled();
    });

    it('confirms with the three lines, then saves and says what was saved', async () => {
        getSettings.mockResolvedValue(settings(FULL_SCAN_ROUTE, 4));
        setRoute.mockResolvedValue(settings(ASSEMBLY_AND_VTK, 4));
        renderCard();

        await userEvent.click(await screen.findByRole('checkbox', { name: 'Зварювання' }));
        await userEvent.click(screen.getByRole('checkbox', { name: 'Паяння' }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти етапи' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('Змінити етапи зі сканером?')).toBeInTheDocument();
        expect(
            within(dialog).getByText('Було: Збірка · Зварювання · Паяння · ВТК'),
        ).toBeInTheDocument();
        expect(within(dialog).getByText('Стане: Збірка · ВТК')).toBeInTheDocument();
        expect(
            within(dialog).getByText(
                'Замовлень у роботі: 4 — їхня готовність перерахується одразу.',
            ),
        ).toBeInTheDocument();
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти етапи' }));

        expect(setRoute).toHaveBeenCalledWith(ASSEMBLY_AND_VTK);
        expect(
            await screen.findByText('Етапи зі сканером збережено: Збірка · ВТК'),
        ).toBeInTheDocument();
    });

    it('offers «Пакування» as the fifth tick and names it last only while it is ticked', async () => {
        renderCard();

        const packing = await screen.findByRole('checkbox', { name: 'Пакування' });
        const boxes = screen.getAllByRole('checkbox');
        expect(boxes).toHaveLength(5);
        expect(boxes[4]).toBe(packing);
        expect(packing).not.toBeChecked();
        const line =
            'Упаковані — останній етап: готовність, відсоток і відправка рахуються по ньому.';
        expect(screen.queryByText(line)).not.toBeInTheDocument();

        await userEvent.click(packing);
        expect(screen.getByText(line)).toBeInTheDocument();
        expect(
            screen.getByText(/Замовлення готове, коли всі вироби пройшли етап «Пакування»\./),
        ).toBeInTheDocument();
    });

    it('saves packing alone, the one tick the plant may keep', async () => {
        getSettings.mockResolvedValue(settings({ ...NOTHING, assembly: true }));
        setRoute.mockResolvedValue(settings({ ...NOTHING, packing: true }));
        renderCard();

        await userEvent.click(await screen.findByRole('checkbox', { name: 'Пакування' }));
        await userEvent.click(screen.getByRole('checkbox', { name: 'Збірка' }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти етапи' }));
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Зберегти етапи',
            }),
        );

        expect(setRoute).toHaveBeenCalledWith({ ...NOTHING, packing: true });
        expect(
            await screen.findByText('Етапи зі сканером збережено: Пакування'),
        ).toBeInTheDocument();
    });

    it('sends nothing when the confirmation is declined', async () => {
        renderCard();

        await userEvent.click(await screen.findByRole('checkbox', { name: 'Паяння' }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти етапи' }));
        const dialog = await screen.findByRole('dialog');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        expect(setRoute).not.toHaveBeenCalled();
    });

    it('puts the saved set back and says the server sentence when the save is refused', async () => {
        const sentence = 'Потрібен хоча б один етап зі сканером.';
        setRoute.mockRejectedValue(new ApiError(422, { detail: sentence }));
        renderCard();

        await userEvent.click(await screen.findByRole('checkbox', { name: 'Паяння' }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти етапи' }));
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Зберегти етапи',
            }),
        );

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.getByRole('checkbox', { name: 'Паяння' })).toBeChecked();
        expect(screen.queryByRole('button', { name: 'Зберегти етапи' })).not.toBeInTheDocument();
    });

    it('gives a viewer without the right one line and no boxes', async () => {
        getSettings.mockResolvedValue(settings(ASSEMBLY_AND_VTK));
        renderCard(false);

        expect(await screen.findByText('Скануємо на етапах: Збірка · ВТК')).toBeInTheDocument();
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    });
});
