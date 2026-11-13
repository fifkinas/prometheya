import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type QualityAlerts, type QualityAnalytics } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import QualityTab from './QualityTab';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getQualityAnalytics: vi.fn(),
        getQualityAlerts: vi.fn(),
        setQualityAlerts: vi.fn(),
    },
}));

// The dictionary has its own tests; here only where it is drawn and with which right.
vi.mock('@/features/control-panel/sections/widgets/DefectReasonsPanel', () => ({
    default: ({ canManage }: { canManage: boolean }) => (
        <div data-testid="defect-reasons">{canManage ? 'editable' : 'read-only'}</div>
    ),
}));

const SETTINGS = {
    defect_alert_percent: 10,
    defect_alert_window_days: 7,
    refusal_streak: 3,
    min_packs: 20,
};

const ALERTS: QualityAlerts = {
    settings: SETTINGS,
    alerts: { total: 0, capped: false, rows: [] },
};

const ANALYTICS: QualityAnalytics = {
    period: { from: '2026-11-07', to: '2026-11-13' },
    totals: { good: 90, defect: 10, defect_rate: 10 },
    by_worker: [],
    by_battery: [],
    by_reason: [],
    by_stage: [],
};

function renderTab(props: {
    part?: 'figures' | 'settings';
    canManage?: boolean;
    canManageProduction?: boolean;
}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <QualityTab
            part={props.part}
            canManage={props.canManage ?? true}
            canManageProduction={props.canManageProduction ?? true}
        />,
        { wrapper },
    );
}

describe('«Якість»: thresholds live on «Налаштування» (P-105b, R7)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(directorApi.getQualityAnalytics).mockResolvedValue(ANALYTICS);
        vi.mocked(directorApi.getQualityAlerts).mockResolvedValue(ALERTS);
    });

    it('«Показники» shows the period and the signals sent, with no threshold inputs', async () => {
        renderTab({ part: 'figures' });

        expect(await screen.findByText('Надіслані сигнали')).toBeInTheDocument();
        expect(
            await screen.findByText(/Пороги змінюються на вкладці «Налаштування»\.$/),
        ).toBeInTheDocument();
        expect(screen.queryByText('Пороги сигналів')).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Частка браку, %')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Зберегти пороги сигналів' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByTestId('defect-reasons')).not.toBeInTheDocument();
    });

    it('«Налаштування» shows the threshold editor first, then the reasons', async () => {
        renderTab({ part: 'settings', canManage: false });

        const heading = await screen.findByText('Пороги сигналів');
        const reasons = screen.getByTestId('defect-reasons');
        expect(reasons).toHaveTextContent('read-only');
        expect(
            heading.compareDocumentPosition(reasons) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
        expect(screen.getByLabelText('Частка браку, %')).toBeEnabled();
        expect(screen.queryByText('Надіслані сигнали')).not.toBeInTheDocument();
        expect(directorApi.getQualityAnalytics).not.toHaveBeenCalled();
    });

    it('«Налаштування» without the production right states the rule and offers no form', async () => {
        renderTab({ part: 'settings', canManageProduction: false });

        expect(
            await screen.findByText(/Змінює той, хто керує виробництвом\.$/),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText('Частка браку, %')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Зберегти пороги сигналів' }),
        ).not.toBeInTheDocument();
        expect(screen.getByTestId('defect-reasons')).toHaveTextContent('editable');
    });

    it('a save on «Налаштування» calls the same route', async () => {
        vi.mocked(directorApi.setQualityAlerts).mockResolvedValue({
            ...SETTINGS,
            refusal_streak: 4,
        });
        renderTab({ part: 'settings' });
        const streak = await screen.findByLabelText('Відмов сканів поспіль');

        await userEvent.clear(streak);
        await userEvent.type(streak, '4');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пороги сигналів' }));

        await waitFor(() =>
            expect(directorApi.setQualityAlerts).toHaveBeenCalledWith({
                defect_alert_percent: 10,
                defect_alert_window_days: 7,
                refusal_streak: 4,
            }),
        );
    });

    it('the legacy all-in-one render draws each piece once', async () => {
        renderTab({});

        expect(await screen.findByText('Пороги сигналів')).toBeInTheDocument();
        expect(await screen.findByText('Надіслані сигнали')).toBeInTheDocument();
        expect(screen.getAllByText(/^Бригадир отримує сигнал/)).toHaveLength(1);
        expect(screen.getAllByTestId('defect-reasons')).toHaveLength(1);
    });
});
