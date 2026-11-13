import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi, type QualityAlerts } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';
import QualityAlertsPanel, { QualityThresholdsPanel } from './QualityAlertsPanel';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getQualityAlerts: vi.fn(),
        setQualityAlerts: vi.fn(),
    },
}));

const SETTINGS = {
    defect_alert_percent: 10,
    defect_alert_window_days: 7,
    refusal_streak: 3,
    min_packs: 20,
};

const ANSWER: QualityAlerts = {
    settings: SETTINGS,
    alerts: {
        total: 2,
        capped: false,
        rows: [
            {
                id: 2,
                at: '2026-11-06T11:40:00+02:00',
                kind: 'streak',
                kind_label: 'Відмови поспіль',
                full_name: 'Тест Зварник',
                battery_name: null,
                workplace_label: 'Зварювання 1',
                window_days: null,
                defects: 3,
                total: null,
                percent: null,
                threshold: 3,
                text: 'Стіл «Зварювання 1»: 3 відмови поспіль (дублікат — 3). Підійдіть.',
                recipients: 0,
            },
            {
                id: 1,
                at: '2026-11-06T09:15:00+02:00',
                kind: 'person',
                kind_label: 'Людина',
                full_name: 'Тест Зварник',
                battery_name: 'PRO-48V',
                workplace_label: null,
                window_days: 7,
                defects: 2,
                total: 20,
                percent: 10,
                threshold: 10,
                text: 'Брак у Тест Зварник за 7 дн.: 2 з 20 (10,0 %), поріг 10 %.',
                recipients: 2,
            },
        ],
    },
};

const RULE =
    'Бригадир отримує сигнал, коли брак людини або виробу за 7 днів сягає 10 % ' +
    '(якщо виготовлено щонайменше 20 пакетів), і коли стіл дає 3 відмови сканів поспіль.';

function wrapperFor() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
}

/** «Показники»: the period's list under a read-only rule. */
function renderList({ showRule }: { showRule?: boolean } = {}) {
    return render(<QualityAlertsPanel from="2026-10-31" to="2026-11-06" showRule={showRule} />, {
        wrapper: wrapperFor(),
    });
}

/** «Налаштування»: the threshold editor. */
function renderPanel({ canEdit = true }: { canEdit?: boolean } = {}) {
    return render(<QualityThresholdsPanel canEdit={canEdit} />, { wrapper: wrapperFor() });
}

describe('the quality signals on «Якість»', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(directorApi.getQualityAlerts).mockResolvedValue(ANSWER);
    });

    it('lists what was sent, newest first, under the rule as one read-only line', async () => {
        renderList();

        expect(
            await screen.findByText(`${RULE} Пороги змінюються на вкладці «Налаштування».`),
        ).toBeInTheDocument();
        expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Зберегти пороги сигналів' }),
        ).not.toBeInTheDocument();
        const texts = screen.getAllByText(/^(Стіл|Брак у)/).map((node) => node.textContent);
        expect(texts[0]).toMatch(/^Стіл «Зварювання 1»/);
        expect(texts[1]).toMatch(/^Брак у Тест Зварник/);
        expect(screen.getByText('Отримали: 2 людини')).toBeInTheDocument();
        expect(screen.getByText(/^Не надіслано нікому/)).toBeInTheDocument();
        expect(directorApi.getQualityAlerts).toHaveBeenCalledWith('2026-10-31', '2026-11-06');
    });

    it('leaves the rule out of the list where the editor states it', async () => {
        renderList({ showRule: false });

        expect(await screen.findByText('Отримали: 2 людини')).toBeInTheDocument();
        expect(screen.queryByText(/^Бригадир отримує сигнал/)).not.toBeInTheDocument();
    });

    it('reads the thresholds for today when there is no period', async () => {
        renderPanel();

        expect(await screen.findByText(RULE)).toBeInTheDocument();
        const today = todayKyivISO();
        expect(directorApi.getQualityAlerts).toHaveBeenCalledWith(today, today);
        expect(screen.getAllByRole('spinbutton')).toHaveLength(3);
    });

    it('gives a reader without the production right the rule and no form', async () => {
        renderPanel({ canEdit: false });

        expect(
            await screen.findByText(/Змінює той, хто керує виробництвом\.$/),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Зберегти пороги сигналів' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
    });

    it('saves the three numbers and shows the stored rule', async () => {
        const stored = { ...SETTINGS, defect_alert_percent: 12 };
        vi.mocked(directorApi.setQualityAlerts).mockImplementation(() => {
            // What the server holds from now on, for the refetch the save starts.
            vi.mocked(directorApi.getQualityAlerts).mockResolvedValue({
                ...ANSWER,
                settings: stored,
            });
            return Promise.resolve(stored);
        });
        renderPanel();
        const percent = await screen.findByLabelText('Частка браку, %');
        const save = screen.getByRole('button', { name: 'Зберегти пороги сигналів' });
        expect(save).toBeDisabled();

        await userEvent.clear(percent);
        await userEvent.type(percent, '12');
        await userEvent.click(save);

        await waitFor(() =>
            expect(directorApi.setQualityAlerts).toHaveBeenCalledWith({
                defect_alert_percent: 12,
                defect_alert_window_days: 7,
                refusal_streak: 3,
            }),
        );
        expect(await screen.findByText(/за 7 днів сягає 12 %/)).toBeInTheDocument();
    });

    it('keeps the typed value and says the server’s sentence when it refuses', async () => {
        const sentence = 'Поріг частки браку — від 1 до 50 %. Введіть ціле число відсотків.';
        vi.mocked(directorApi.setQualityAlerts).mockRejectedValue(
            new ApiError(422, { detail: sentence }),
        );
        renderPanel();
        const percent = await screen.findByLabelText('Частка браку, %');

        await userEvent.clear(percent);
        await userEvent.type(percent, '60');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пороги сигналів' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(percent).toHaveValue(60);
        expect(screen.getByText(/за 7 днів сягає 10 %/)).toBeInTheDocument();
    });

    it('refuses an empty field before asking the server', async () => {
        renderPanel();
        const streak = await screen.findByLabelText('Відмов сканів поспіль');

        await userEvent.clear(streak);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пороги сигналів' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Введіть ціле число в кожне з трьох полів.',
        );
        expect(directorApi.setQualityAlerts).not.toHaveBeenCalled();
    });

    it('says a quiet period was quiet', async () => {
        vi.mocked(directorApi.getQualityAlerts).mockResolvedValue({
            ...ANSWER,
            alerts: { total: 0, capped: false, rows: [] },
        });
        renderList();

        expect(await screen.findByText('За період сигналів не було')).toBeInTheDocument();
    });
});
