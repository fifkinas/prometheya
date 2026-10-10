import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import LabelLayoutsCard from './LabelLayoutsCard';
import { labelLayoutsApi, type LayoutRow } from '@/api/labelLayouts.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * «Макети наклейок» as a list («П-9»): one row per kind and roll, the printing
 * version beside it, «Як у коді» when nobody has saved one.
 */

vi.mock('@/api/labelLayouts.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/labelLayouts.api')>();
    return {
        ...actual,
        labelLayoutsApi: {
            list: vi.fn(),
            detail: vi.fn(),
            preview: vi.fn(),
            save: vi.fn(),
            restore: vi.fn(),
            testPrint: vi.fn(),
        },
    };
});

const api = vi.mocked(labelLayoutsApi);

const row = (over: Partial<LayoutRow>): LayoutRow => ({
    kind: 'unit_qr',
    label_uk: 'Етикетка виробу',
    roll: { w: 58, h: 40 },
    printers: [{ code: 'spec', label_uk: 'Великі наклейки' }],
    active: null,
    versions: 0,
    ...over,
});

function renderCard() {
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
    return render(<LabelLayoutsCard />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('LabelLayoutsCard', () => {
    it('lists every kind on its roll with what prints there now', async () => {
        api.list.mockResolvedValue([
            row({
                active: {
                    version: 2,
                    is_active: true,
                    created_by_name: 'Тест Директор',
                    created_at: '2026-10-09T08:00:00+00:00',
                    note: '',
                },
                versions: 2,
            }),
            row({
                kind: 'battery_small',
                label_uk: 'Батарея (мала)',
                roll: { w: 65, h: 20 },
                printers: [{ code: 'batteries', label_uk: 'Батареї' }],
            }),
            row({
                kind: 'box',
                label_uk: 'Коробка',
                roll: { w: 65, h: 20 },
                printers: [],
                versions: 1,
            }),
        ]);
        renderCard();

        expect(await screen.findByText('Етикетка виробу · рулон 58 × 40')).toBeInTheDocument();
        expect(screen.getByText(/^Версія 2 — Тест Директор, /)).toBeInTheDocument();
        expect(screen.getByText('Як у коді')).toBeInTheDocument();
        expect(screen.getByText('Як у коді (збережених версій: 1)')).toBeInTheDocument();
        expect(screen.getByText('Зараз жоден принтер не тримає цей рулон')).toBeInTheDocument();
        expect(screen.getAllByRole('button', { name: 'Редагувати' })).toHaveLength(3);
    });

    it('«Редагувати» opens the editor in place of the list', async () => {
        const user = userEvent.setup();
        api.list.mockResolvedValue([row({})]);
        api.detail.mockReturnValue(new Promise(() => undefined));
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Редагувати' }));

        await waitFor(() => expect(api.detail).toHaveBeenCalledWith('unit_qr', { w: 58, h: 40 }));
        expect(screen.queryByRole('button', { name: 'Редагувати' })).not.toBeInTheDocument();
    });

    it('says so when the list cannot be read', async () => {
        api.list.mockRejectedValue(new Error('Немає доступу'));
        renderCard();

        expect(
            await screen.findByText('Не вдалося завантажити макети: Немає доступу'),
        ).toBeInTheDocument();
    });
});
