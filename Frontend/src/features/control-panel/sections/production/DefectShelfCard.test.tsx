import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type DefectShelfUnit } from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { shortSerial } from '@/lib/serial';
import DefectShelfCard from './DefectShelfCard';
import { shelfUnit } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: { ...actual.productionApi, rework: vi.fn(), scrap: vi.fn() },
    };
});

const UNIT = shelfUnit();

function renderShelf(canCorrect = true, units: DefectShelfUnit[] = [UNIT]) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<DefectShelfCard units={units} canCorrect={canCorrect} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.rework).mockResolvedValue({ ...UNIT, current_stage: 'welded' });
    vi.mocked(productionApi.scrap).mockResolvedValue({ ...UNIT, current_stage: 'scrapped' });
});

describe('DefectShelfCard', () => {
    it('sends a pack to rework at once, without asking', async () => {
        renderShelf();

        await userEvent.click(screen.getByRole('button', { name: 'На переробку' }));

        await waitFor(() => expect(productionApi.rework).toHaveBeenCalledWith(UNIT.serial));
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('scraps only after the serial is typed back', async () => {
        renderShelf();

        await userEvent.click(screen.getByRole('button', { name: 'Списати' }));

        const dialog = await screen.findByRole('dialog');
        const confirmButton = within(dialog).getByRole('button', { name: 'Списати' });
        expect(confirmButton).toBeDisabled();
        expect(productionApi.scrap).not.toHaveBeenCalled();

        await userEvent.type(
            within(dialog).getByLabelText(/Щоб підтвердити/),
            shortSerial(UNIT.serial),
        );
        expect(confirmButton).toBeEnabled();
        await userEvent.click(confirmButton);

        await waitFor(() => expect(productionApi.scrap).toHaveBeenCalledWith(UNIT.serial));
    });

    it('dates each pack, since the shelf is what stands there now, not one day', () => {
        renderShelf(true, [shelfUnit({ defect_at: '2026-09-08T08:30:00Z' })]);

        expect(
            screen.getByText('Що лежить на полиці зараз, незалежно від обраного дня.'),
        ).toBeInTheDocument();
        // 11:30 in Kyiv on 08.09: September is UTC+3.
        expect(screen.getByText(/, 08\.09 о 11:30$/)).toBeInTheDocument();
    });

    it('names who made the defect beside who found it', () => {
        renderShelf(true, [
            shelfUnit({ made_by_name: 'Шевченко Іван', made_stage: 'soldered' }),
            shelfUnit({ id: 18, serial: '0000000126', defect_stage: 'ВТК', made_by_name: null }),
        ]);

        expect(
            screen.getByText(
                /^Непропай, етап: Паяння, зробив: Шевченко Іван, виявив: Петренко Петро/,
            ),
        ).toBeInTheDocument();
        // «ВТК» names no stage, so nobody is charged by a guess.
        expect(
            screen.getByText(/^Непропай, етап: ВТК, виявив: Петренко Петро/),
        ).toBeInTheDocument();
    });

    it('draws no exits for a viewer without correct_production («КЯ-4»)', () => {
        renderShelf(false);

        expect(screen.getByText(`№ ${shortSerial(UNIT.serial)}`)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'На переробку' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Списати' })).not.toBeInTheDocument();
    });
});
