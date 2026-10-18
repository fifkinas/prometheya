import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import LabelLayoutEditor from './LabelLayoutEditor';
import { ApiError } from '@/api/client';
import { labelLayoutsApi, type LayoutDetail, type LayoutItem } from '@/api/labelLayouts.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * The label editor («П-9»): the server draws, the person drags, the history comes back.
 *
 * What is pinned: every change asks the server for its picture with the draft
 * as it stands; a drag lands on whole dots; Ctrl+Z takes a change back; the
 * server's refusal is shown in its own words and «Зберегти» says why it is
 * off; a stale save names who saved first and offers «Відкрити заново»; and
 * dropping a draft is the one thing that asks first.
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

const QR: LayoutItem = { kind: 'qr', field: 'qr', x: 16, y: 48, mul: 8 };
const SERIAL: LayoutItem = {
    kind: 'text',
    field: 'serial',
    x: 216,
    y: 105,
    font: 'D',
    mult: 1,
    bold: true,
};

const detailOf = (over: Partial<LayoutDetail> = {}): LayoutDetail => ({
    kind: 'unit_qr',
    label_uk: 'Етикетка виробу',
    roll: { w: 58, h: 40 },
    printers: [{ code: 'spec', label_uk: 'Великі наклейки' }],
    fields: [
        { name: 'qr', caption: 'QR-код', widest: 0, optional: false },
        { name: 'serial', caption: 'Серійний номер', widest: 10, optional: true },
        { name: 'date', caption: 'Дата', widest: 10, optional: true },
        { name: 'article', caption: 'Артикул', widest: 27, optional: true },
        { name: 'free', caption: 'Вільний рядок', widest: 40, optional: true },
    ],
    cells: { D: [16, 24], G: [38, 57] },
    measured_fonts: ['D'],
    dots_per_mm: 8,
    margin_dots: 16,
    qr_modules: 21,
    qr_quiet_modules: 4,
    mult_max: 4,
    mul_min: 4,
    mul_max: 8,
    free_max: 40,
    free_count_max: 2,
    code_items: [QR, SERIAL],
    active_items: null,
    active_version: null,
    newest_version: 0,
    versions: [],
    ...over,
});

function renderEditor(detail: LayoutDetail = detailOf()) {
    api.detail.mockResolvedValue(detail);
    const onClose = vi.fn();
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
    render(<LabelLayoutEditor kind={detail.kind} roll={detail.roll} onClose={onClose} />, {
        wrapper,
    });
    return { onClose };
}

const lastPreviewItems = () => api.preview.mock.calls.at(-1)?.[1].items ?? [];

beforeEach(() => {
    vi.clearAllMocks();
    api.preview.mockResolvedValue({ png: 'iVBORw0KGgo=', warnings: [] });
});

describe('LabelLayoutEditor', () => {
    it('opens on the code layout and asks the server to draw it', async () => {
        renderEditor();

        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
        expect(api.preview).toHaveBeenCalledWith('unit_qr', {
            w: 58,
            h: 40,
            items: [QR, SERIAL],
        });
        expect(
            await screen.findByAltText(/Макет «Етикетка виробу» на рулоні 58 × 40/),
        ).toBeInTheDocument();
        expect(
            screen.getByText(/Збережений макет друкують усі принтери з рулоном 58 × 40: Великі/),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Друкується макет, зашитий у код — ще ніхто не змінював.'),
        ).toBeInTheDocument();
    });

    it('a field switched on lands clear of the quiet zone and is drawn by the server', async () => {
        const user = userEvent.setup();
        renderEditor(detailOf({ code_items: [QR] }));
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));

        await user.click(await screen.findByRole('switch', { name: 'Дата' }));

        // The quiet zone of a module-8 symbol at (16, 48) ends at x = 216.
        await waitFor(() =>
            expect(lastPreviewItems()).toContainEqual(
                expect.objectContaining({ field: 'date', x: 216, y: 16 }),
            ),
        );
    });

    it('a drag ends on whole dots, and Ctrl+Z takes it back', async () => {
        renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));

        const handle = await screen.findByRole('button', { name: /^Серійний номер:/ });
        fireEvent.pointerDown(handle, { button: 0, clientX: 100, clientY: 100, pointerId: 1 });
        // The canvas draws a 58 mm roll at 720 / 464 px a dot: 31 px is 20 dots.
        fireEvent.pointerMove(handle, { clientX: 131, clientY: 100, pointerId: 1 });
        fireEvent.pointerUp(handle, { clientX: 131, clientY: 100, pointerId: 1 });

        await waitFor(() =>
            expect(lastPreviewItems()).toContainEqual({ ...SERIAL, x: 236, y: 105 }),
        );

        fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
        await waitFor(() => expect(lastPreviewItems()).toEqual([QR, SERIAL]));
        expect(screen.getByRole('button', { name: 'Повернути' })).toBeDisabled();
    });

    it('a refused draft shows the server sentence and the save says why it is off', async () => {
        const user = userEvent.setup();
        renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
        api.preview.mockRejectedValueOnce(
            new ApiError(422, {
                detail: 'Рядок «Артикул» (до 27 символів) не вміщається на рулоні 58 × 40: входить 25 символів.',
            }),
        );

        await user.click(screen.getByRole('switch', { name: 'Артикул' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Рядок «Артикул» (до 27 символів) не вміщається',
        );
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(
            screen.getByText('Спершу виправте те, що написано червоним під наклейкою'),
        ).toBeInTheDocument();
    });

    it('a save sends the draft over the newest version and goes back to the list', async () => {
        const user = userEvent.setup();
        api.save.mockResolvedValue(detailOf({ active_version: 1, newest_version: 1 }));
        const { onClose } = renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
        expect(screen.getByText('Змін немає — друкується саме цей макет')).toBeInTheDocument();

        await user.click(screen.getByRole('switch', { name: 'Серійний номер' }));
        await waitFor(() => expect(lastPreviewItems()).toEqual([QR]));
        await user.type(screen.getByLabelText('Що змінили (необов’язково)'), 'Лише QR');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(onClose).toHaveBeenCalled());
        expect(api.save).toHaveBeenCalledWith('unit_qr', {
            w: 58,
            h: 40,
            items: [QR],
            note: 'Лише QR',
            over_version: 0,
        });
    });

    it('on a roll no card holds, a save and its version wait for a printer instead of printing', async () => {
        // «П-9b»: nothing prints off a roll nobody holds, so neither the toast
        // nor the badge may say it does.
        const user = userEvent.setup();
        const version = {
            version: 1,
            is_active: true,
            created_by_name: 'Тест Директор',
            created_at: '2026-10-18T09:00:00+00:00',
            note: '',
        };
        api.save.mockResolvedValue(
            detailOf({
                printers: [],
                active_items: [QR],
                active_version: 1,
                newest_version: 1,
                versions: [version],
            }),
        );
        renderEditor(detailOf({ roll: { w: 47, h: 33 }, printers: [] }));
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));

        await user.click(screen.getByRole('switch', { name: 'Серійний номер' }));
        await waitFor(() => expect(lastPreviewItems()).toEqual([QR]));
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText("Збережено. Друкуватиметься, коли рулон з'явиться на принтері"),
        ).toBeInTheDocument();
        expect(screen.queryByText(/друкується так з наступної наклейки/)).not.toBeInTheDocument();
    });

    it('on a roll no card holds, the saved version is not marked as printing', async () => {
        renderEditor(
            detailOf({
                roll: { w: 47, h: 33 },
                printers: [],
                active_items: [QR],
                active_version: 1,
                newest_version: 1,
                versions: [
                    {
                        version: 1,
                        is_active: true,
                        created_by_name: 'Тест Директор',
                        created_at: '2026-10-18T09:00:00+00:00',
                        note: '',
                    },
                ],
            }),
        );

        expect(
            await screen.findByText('збережено, принтера з цим рулоном ще немає'),
        ).toBeInTheDocument();
        expect(screen.queryByText('друкується')).not.toBeInTheDocument();
    });

    it('a stale save names who saved first and offers to open the layout again', async () => {
        const user = userEvent.setup();
        api.save.mockRejectedValue(
            new ApiError(409, {
                detail: 'Тест Директор вже зберіг версію 2 о 10:41 10.10. Ваші зміни не записано — відкрийте макет заново',
                code: 'stale_version',
            }),
        );
        renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));

        await user.click(screen.getByRole('switch', { name: 'Серійний номер' }));
        await waitFor(() => expect(lastPreviewItems()).toEqual([QR]));
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(/Тест Директор вже зберіг версію 2 о 10:41/),
        ).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Відкрити заново' }));
        await waitFor(() => expect(api.detail).toHaveBeenCalledTimes(2));
    });

    it('cancel leaves at once when nothing changed and asks first when something did', async () => {
        const user = userEvent.setup();
        const first = renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
        await user.click(screen.getByRole('button', { name: 'Скасувати' }));
        expect(first.onClose).toHaveBeenCalledTimes(1);
        expect(screen.queryByText('Скасувати зміни в макеті?')).not.toBeInTheDocument();
    });

    it('a changed draft is dropped only after the person says so', async () => {
        const user = userEvent.setup();
        const { onClose } = renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
        await user.click(screen.getByRole('switch', { name: 'Дата' }));

        await user.click(screen.getByRole('button', { name: 'Скасувати' }));
        expect(await screen.findByText('Скасувати зміни в макеті?')).toBeInTheDocument();
        expect(onClose).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Скасувати зміни' }));
        await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    });

    it('the printing version is marked and every other one comes back', async () => {
        const user = userEvent.setup();
        api.restore.mockResolvedValue(detailOf({ active_version: 3, newest_version: 3 }));
        renderEditor(
            detailOf({
                active_items: [QR],
                active_version: 2,
                newest_version: 2,
                versions: [
                    {
                        version: 2,
                        is_active: true,
                        created_by_name: 'Тест Директор',
                        created_at: '2026-10-10T08:00:00+00:00',
                        note: 'Лише QR',
                    },
                    {
                        version: 1,
                        is_active: false,
                        created_by_name: 'Тест Директор',
                        created_at: '2026-10-09T08:00:00+00:00',
                        note: '',
                    },
                ],
            }),
        );
        await waitFor(() =>
            expect(api.preview).toHaveBeenCalledWith('unit_qr', {
                w: 58,
                h: 40,
                items: [QR],
            }),
        );

        expect(screen.getByText('друкується')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Повернути цю версію' }));
        await waitFor(() =>
            expect(api.restore).toHaveBeenCalledWith('unit_qr', { w: 58, h: 40 }, 1),
        );
        expect(screen.getByRole('button', { name: 'Повернути як у коді' })).toBeInTheDocument();
    });

    it('the test print sends the unsaved draft to the machine holding the roll', async () => {
        const user = userEvent.setup();
        api.testPrint.mockResolvedValue({
            status: 'success',
            state: 'serial',
            device: '/dev/usb/lp2',
        });
        renderEditor();
        await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));

        await user.click(screen.getByRole('button', { name: 'Надрукувати пробну' }));

        await waitFor(() =>
            expect(api.testPrint).toHaveBeenCalledWith('unit_qr', {
                w: 58,
                h: 40,
                items: [QR, SERIAL],
                printer_code: 'spec',
            }),
        );
    });
});
