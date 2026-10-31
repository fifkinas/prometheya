import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type ChangeBatteryResult } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';

import ChangeArticleModal, { type ChangeArticleItem } from './ChangeArticleModal';
import { composeReason } from './changeReason';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getChangeBatteryOptions: vi.fn(),
            changeBattery: vi.fn(),
            reprintChanged: vi.fn(),
        },
    };
});

const OLD = 'PRO-3S6P-21700-50S-01';
const NEW = 'PRO-6S3P-21700-50S-01';
const REASON = 'Працівник обрав не той виріб';

const ITEMS: ChangeArticleItem[] = [
    {
        serial: '0000000101',
        battery_name: OLD,
        stage: 'Зварено',
        maker: 'Коваль Марія',
        at: '2026-10-28T07:10:00Z',
    },
    {
        serial: '0000000102',
        battery_name: OLD,
        stage: 'Зварено',
        maker: 'Коваль Марія',
        at: '2026-10-28T07:15:00Z',
    },
];

const result = (over: Partial<ChangeBatteryResult> = {}): ChangeBatteryResult => ({
    preview: true,
    to_battery_id: 2,
    to_battery_name: NEW,
    rows: [
        { serial: '0000000101', from_battery_name: OLD, ok: true, detail: null },
        {
            serial: '0000000102',
            from_battery_name: OLD,
            ok: false,
            detail: '28.10.2026 у Коваль Марія вже оплачено — зміна виробу змінила б оплачений день.',
        },
    ],
    changed: 0,
    default_printer_id: 5,
    ...over,
});

function renderModal(onClose = vi.fn(), onChanged = vi.fn()) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ChangeArticleModal items={ITEMS} onClose={onClose} onChanged={onChanged} />
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { onClose, onChanged };
}

async function pickArticleAndReason() {
    await userEvent.click(await screen.findByRole('button', { name: new RegExp(NEW) }));
    await userEvent.click(screen.getByRole('radio', { name: REASON }));
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getChangeBatteryOptions).mockResolvedValue({
        batteries: [
            { id: 1, name: OLD, display_name: null, color: null },
            { id: 2, name: NEW, display_name: '6S3P 50S', color: null },
        ],
        current_battery_id: 2,
        reasons: [REASON, 'Стіл стояв на іншому поточному виробі', 'Змінено замовлення', 'Інше…'],
        printers: [
            { id: 5, label_uk: 'Принтер збірки', is_active: true },
            { id: 6, label_uk: 'Принтер складу', is_active: true },
        ],
        fallback_label: 'Godex офіс',
    });
});

describe('ChangeArticleModal', () => {
    it('marks the plant’s current card and keeps «Переглянути» shut until a reason is chosen', async () => {
        renderModal();

        const current = await screen.findByRole('button', { name: new RegExp(NEW) });
        expect(within(current).getByText('поточний')).toBeInTheDocument();
        await userEvent.click(current);
        expect(screen.getByRole('button', { name: 'Переглянути' })).toBeDisabled();

        await userEvent.click(screen.getByRole('radio', { name: 'Інше…' }));
        await userEvent.type(screen.getByLabelText('Що сталося'), 'ok');
        // «Інше: ok» is five characters, the server's floor.
        expect(screen.getByRole('button', { name: 'Переглянути' })).toBeEnabled();
    });

    it('shows a verdict per pack and offers to change only those that pass', async () => {
        vi.mocked(productionApi.changeBattery).mockResolvedValue(result());
        renderModal();
        await pickArticleAndReason();

        await userEvent.click(screen.getByRole('button', { name: 'Переглянути' }));

        expect(productionApi.changeBattery).toHaveBeenCalledWith({
            serials: ['0000000101', '0000000102'],
            to_battery_id: 2,
            reason: REASON,
            preview: true,
        });
        expect(await screen.findByText('можна змінити')).toBeInTheDocument();
        expect(screen.getByText(/вже оплачено/)).toBeInTheDocument();
        expect(
            screen.getByText(`Буде змінено 1 з 2 на «${NEW}».`, { exact: false }),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Змінити 1' })).toBeEnabled();
    });

    it('a changed choice drops the verdicts, so a commit never answers an older question', async () => {
        vi.mocked(productionApi.changeBattery).mockResolvedValue(result());
        renderModal();
        await pickArticleAndReason();
        await userEvent.click(screen.getByRole('button', { name: 'Переглянути' }));
        await screen.findByText('можна змінити');

        await userEvent.click(screen.getByRole('radio', { name: 'Змінено замовлення' }));

        expect(screen.queryByText('можна змінити')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Переглянути' })).toBeInTheDocument();
    });

    it('a refused commit stays in the dialog in the server’s words and is not reported as done', async () => {
        const refusal = 'Жоден виріб не змінено. Виріб уже цей — змінювати нічого.';
        vi.mocked(productionApi.changeBattery)
            .mockResolvedValueOnce(result())
            .mockRejectedValueOnce(new ApiError(409, { detail: refusal }));
        const { onChanged, onClose } = renderModal();
        await pickArticleAndReason();
        await userEvent.click(screen.getByRole('button', { name: 'Переглянути' }));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити 1' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
        expect(screen.queryByText(/Змінено виріб/)).not.toBeInTheDocument();
        expect(onChanged).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
    });

    it('after the change offers the labels again on the first table’s printer', async () => {
        vi.mocked(productionApi.changeBattery)
            .mockResolvedValueOnce(result())
            .mockResolvedValueOnce(result({ preview: false, changed: 1 }));
        vi.mocked(productionApi.reprintChanged).mockResolvedValue({
            requested: 1,
            printer_label: 'Принтер складу',
            unprinted: [],
            detail: null,
        });
        const { onChanged, onClose } = renderModal();
        await pickArticleAndReason();
        await userEvent.click(screen.getByRole('button', { name: 'Переглянути' }));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити 1' }));

        expect(
            await screen.findByText(`Етикетки 1 шт надруковано для «${OLD}». Передрукувати для`, {
                exact: false,
            }),
        ).toBeInTheDocument();
        expect(onChanged).toHaveBeenCalledTimes(1);
        const printer = screen.getByLabelText('Принтер');
        expect(printer).toHaveValue('5');
        // The refused pack is named, with its reason, on the same screen.
        expect(screen.getByText('Не змінено: 1')).toBeInTheDocument();

        await userEvent.selectOptions(printer, '6');
        await userEvent.click(screen.getByRole('button', { name: 'Передрукувати 1' }));

        expect(productionApi.reprintChanged).toHaveBeenCalledWith({
            serials: ['0000000101'],
            printer_id: 6,
        });
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('«Пізніше» closes without printing', async () => {
        vi.mocked(productionApi.changeBattery)
            .mockResolvedValueOnce(result())
            .mockResolvedValueOnce(
                result({ preview: false, changed: 1, default_printer_id: null }),
            );
        const { onClose } = renderModal();
        await pickArticleAndReason();
        await userEvent.click(screen.getByRole('button', { name: 'Переглянути' }));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити 1' }));

        // No printer of the table's own: the plant-wide machine is the default.
        expect(await screen.findByLabelText('Принтер')).toHaveValue('plant');
        await userEvent.click(screen.getByRole('button', { name: 'Пізніше' }));

        expect(productionApi.reprintChanged).not.toHaveBeenCalled();
        expect(onClose).toHaveBeenCalledTimes(1);
    });
});

describe('composeReason', () => {
    it('stores «Інше…» as the label and the person’s own words', () => {
        expect(composeReason('Інше…', true, '  стіл   переставили ')).toBe(
            'Інше: стіл переставили',
        );
        expect(composeReason('Інше…', true, '   ')).toBe('');
        expect(composeReason(REASON, false, 'ignored')).toBe(REASON);
    });
});
