import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import LabelLayoutsCard from './LabelLayoutsCard';
import { ApiError } from '@/api/client';
import {
    labelLayoutsApi,
    type LayoutDetail,
    type LayoutRoll,
    type LayoutRow,
    type PlantRoll,
} from '@/api/labelLayouts.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * «Макети наклейок» as a list («П-9»): one row per kind and roll, the printing
 * version beside it, «Як у коді» when nobody has saved one; and under it the
 * band that opens the editor on a roll no card holds yet («П-9b»).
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

/** The editor's start for a box sticker on a roll no card holds: no machines, the code's layout. */
const detailOn = (kind: string, roll: LayoutRoll): LayoutDetail => ({
    kind,
    label_uk: 'Коробка',
    roll,
    printers: [],
    fields: [{ name: 'name', caption: 'Назва', widest: 27, optional: false }],
    cells: { D: [16, 24] },
    measured_fonts: ['D'],
    dots_per_mm: 8,
    margin_dots: 16,
    qr_modules: null,
    qr_quiet_modules: 4,
    mult_max: 4,
    mul_min: 4,
    mul_max: 8,
    free_max: 40,
    free_count_max: 2,
    code_items: [{ kind: 'text', field: 'name', x: 16, y: 16, font: 'D', mult: 1, bold: false }],
    active_items: null,
    active_version: null,
    newest_version: 0,
    versions: [],
});

const ROLLS: PlantRoll[] = [
    {
        w: 30,
        h: 20,
        printers: [
            { code: 'people', label_uk: 'Працівники' },
            { code: 'table_1_0', label_uk: 'Принтер столу «Місце Збирання 1_0»' },
        ],
    },
    { w: 58, h: 40, printers: [{ code: 'spec', label_uk: 'Великі наклейки' }] },
];

const listOf = (rows: LayoutRow[], rolls: PlantRoll[] = ROLLS) => ({ rows, rolls });

describe('LabelLayoutsCard', () => {
    it('lists every kind on its roll with what prints there now', async () => {
        api.list.mockResolvedValue(
            listOf([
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
            ]),
        );
        renderCard();

        expect(await screen.findByText('Етикетка виробу · рулон 58 × 40')).toBeInTheDocument();
        expect(screen.getByText(/^Версія 2 - Тест Директор, /)).toBeInTheDocument();
        expect(screen.getByText('Як у коді')).toBeInTheDocument();
        expect(screen.getByText('Як у коді (збережених версій: 1)')).toBeInTheDocument();
        expect(screen.getByText('Зараз жоден принтер не тримає цей рулон')).toBeInTheDocument();
        expect(screen.getAllByRole('button', { name: 'Редагувати' })).toHaveLength(3);
    });

    it('«Редагувати» opens the editor in place of the list', async () => {
        const user = userEvent.setup();
        api.list.mockResolvedValue(listOf([row({})]));
        api.detail.mockReturnValue(new Promise(() => undefined));
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Редагувати' }));

        await waitFor(() => expect(api.detail).toHaveBeenCalledWith('unit_qr', { w: 58, h: 40 }));
        expect(screen.queryByRole('button', { name: 'Редагувати' })).not.toBeInTheDocument();
    });

    it('offers every roll the plant holds, named by its machines, and another size', async () => {
        const user = userEvent.setup();
        api.list.mockResolvedValue(listOf([row({})]));
        renderCard();

        const roll = await screen.findByLabelText('Рулон');
        expect(
            within(roll)
                .getAllByRole('option')
                .map((option) => option.textContent),
        ).toEqual([
            '30 × 20 - Працівники, Принтер столу «Місце Збирання 1_0»',
            '58 × 40 - Великі наклейки',
            'Інший розмір',
        ]);
        expect(screen.queryByLabelText('Ширина, мм')).not.toBeInTheDocument();

        await user.selectOptions(roll, 'other');

        expect(screen.getByLabelText('Ширина, мм')).toBeInTheDocument();
        expect(screen.getByLabelText('Висота, мм')).toBeInTheDocument();
    });

    it('«Відкрити редактор» opens the editor on the roll typed in', async () => {
        const user = userEvent.setup();
        api.list.mockResolvedValue(
            listOf([row({}), row({ kind: 'box', label_uk: 'Коробка', roll: { w: 65, h: 20 } })]),
        );
        api.detail.mockResolvedValue(detailOn('box', { w: 47, h: 33 }));
        api.preview.mockReturnValue(new Promise(() => undefined));
        renderCard();

        await user.selectOptions(await screen.findByLabelText('Наклейка'), 'box');
        await user.selectOptions(screen.getByLabelText('Рулон'), 'other');
        await user.type(screen.getByLabelText('Ширина, мм'), '47');
        await user.type(screen.getByLabelText('Висота, мм'), '33');
        await user.click(screen.getByRole('button', { name: 'Відкрити редактор' }));

        await waitFor(() =>
            expect(
                screen.queryByRole('button', { name: 'Відкрити редактор' }),
            ).not.toBeInTheDocument(),
        );
        expect(api.detail).toHaveBeenCalledWith('box', { w: 47, h: 33 });
        expect(screen.queryByRole('button', { name: 'Редагувати' })).not.toBeInTheDocument();
    });

    it('a size outside 10–300 mm is said under the fields and asks nothing', async () => {
        const user = userEvent.setup();
        api.list.mockResolvedValue(listOf([row({})]));
        renderCard();

        await user.selectOptions(await screen.findByLabelText('Рулон'), 'other');
        await user.type(screen.getByLabelText('Ширина, мм'), '5');
        await user.type(screen.getByLabelText('Висота, мм'), '20');
        await user.click(screen.getByRole('button', { name: 'Відкрити редактор' }));

        expect(screen.getByRole('alert')).toHaveTextContent(
            'Ширина й висота рулону - цілі міліметри від 10 до 300.',
        );
        expect(api.detail).not.toHaveBeenCalled();
    });

    it('a roll the kind cannot hold shows the server sentence and opens nothing', async () => {
        const user = userEvent.setup();
        const sentence = 'Наклейка занадто мала для друку. Перевірте розміри в картці принтера.';
        api.list.mockResolvedValue(listOf([row({})]));
        api.detail.mockRejectedValue(new ApiError(422, { detail: sentence }));
        renderCard();

        await user.selectOptions(await screen.findByLabelText('Рулон'), 'other');
        await user.type(screen.getByLabelText('Ширина, мм'), '20');
        await user.type(screen.getByLabelText('Висота, мм'), '10');
        await user.click(screen.getByRole('button', { name: 'Відкрити редактор' }));

        // A typed size has no card to check: the repair is a bigger size.
        expect(await screen.findByRole('alert')).toHaveTextContent(
            `${sentence} Оберіть більший розмір.`,
        );
        expect(api.detail).toHaveBeenCalledWith('unit_qr', { w: 20, h: 10 });
        expect(screen.getByRole('button', { name: 'Редагувати' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Відкрити редактор' })).toBeInTheDocument();
    });

    it('a refused roll some card holds keeps the server sentence as it is', async () => {
        const user = userEvent.setup();
        const sentence = 'Наклейка занадто мала для друку. Перевірте розміри в картці принтера.';
        api.list.mockResolvedValue(listOf([row({})]));
        api.detail.mockRejectedValue(new ApiError(422, { detail: sentence }));
        renderCard();

        await user.click(await screen.findByRole('button', { name: 'Відкрити редактор' }));

        expect((await screen.findByRole('alert')).textContent).toBe(sentence);
        expect(api.detail).toHaveBeenCalledWith('unit_qr', { w: 30, h: 20 });
    });

    it('says so when the list cannot be read', async () => {
        api.list.mockRejectedValue(new Error('Немає доступу'));
        renderCard();

        expect(
            await screen.findByText('Не вдалося завантажити макети: Немає доступу'),
        ).toBeInTheDocument();
    });
});
