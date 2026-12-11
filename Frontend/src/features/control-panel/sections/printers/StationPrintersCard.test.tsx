import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import StationPrintersCard from './StationPrintersCard';
import { ApiError } from '@/api/client';
import { devicesApi } from '@/api/devices.api';
import { productionApi } from '@/api/production.api';
import { staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { assemblyTable, stationCard, stationDevice, stationPcPrinters } from '@/test/stationPcs';

/**
 * «Принтери столів» since «С-3»: the PC is the row, and a Godex plugged into
 * it announces itself.
 *
 * Two things are pinned here above all. The band «Новий принтер» with
 * «Прикріпити» is «П-11»'s whole promise — nobody reads a serial off a label and
 * types it — so the attach is walked end to end, with the server's refusal read
 * in place. And `agent_mock` is a danger: the 26.09 silence (a table «printing»
 * into MOCK with no word on any screen) is what the card must never repeat.
 */

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: { newEnrollmentCode: vi.fn(), revokePrintAgent: vi.fn(), testPrint: vi.fn() },
    };
});

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return {
        ...actual,
        devicesApi: { getStationPrinters: vi.fn(), addPc: vi.fn(), attach: vi.fn() },
    };
});

vi.mock('@/api/production.api', () => ({
    productionApi: { getWorkplaces: vi.fn() },
}));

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
    return { ...render(<StationPrintersCard />, { wrapper }), queryClient };
}

const page = (...pcs: ReturnType<typeof stationPcPrinters>[]) => ({
    pcs,
    cards_without_pc: [],
});

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(page(stationPcPrinters()));
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([assemblyTable()]);
    vi.mocked(staffApi.testPrint).mockResolvedValue({
        status: 'success',
        state: 'serial',
        device: '/dev/usb/lp0',
    });
});

describe('StationPrintersCard', () => {
    it('keeps the PCs a failed poll could not replace, and says so', async () => {
        const { queryClient } = renderCard();
        expect(await screen.findByText('ПК «Збирання 1»')).toBeInTheDocument();

        vi.mocked(devicesApi.getStationPrinters).mockRejectedValue(new ApiError(502, null));
        await queryClient.refetchQueries({ queryKey: staffKeys.stationPrinters() });

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список ПК і принтерів не оновився, показано останній',
        );
        expect(screen.getByText('ПК «Збирання 1»')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('says a first read that failed, with the way to try again', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockRejectedValue(new ApiError(502, null));
        renderCard();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Список ПК і принтерів не завантажився',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('groups the printers under the PC that prints them', async () => {
        renderCard();

        expect(await screen.findByText('ПК «Збирання 1»')).toBeInTheDocument();
        expect(screen.getByText("на зв'язку")).toBeInTheDocument();
        expect(screen.getByText('Принтер столу «Складання 1»')).toBeInTheDocument();
        expect(screen.getByText('принтер видно')).toBeInTheDocument();
        expect(screen.getByText('друкує для: «Складання 1»')).toBeInTheDocument();
        expect(screen.getByText('station-1')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Тестовий друк' })).toBeInTheDocument();
    });

    // «З-0»: the verdict is per machine, so the table's own Godex is asked the
    // same question as the server room's, through its card.
    it("asks the table's Godex for the unit QR as a bitmap when that is the pick", async () => {
        renderCard();
        const user = userEvent.setup();

        await user.selectOptions(await screen.findByLabelText('Що надрукує тест'), 'bitmap');
        await user.click(screen.getByRole('button', { name: 'Тестовий друк' }));

        await waitFor(() => {
            expect(staffApi.testPrint).toHaveBeenCalledWith('st_1', 'bitmap');
        });
        expect(
            await screen.findByText('Тест QR растром (1 етикетка) відправлено на /dev/usb/lp0'),
        ).toBeInTheDocument();
    });

    it('a plain press still prints the plain test', async () => {
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Тестовий друк' }));

        await waitFor(() => {
            expect(staffApi.testPrint).toHaveBeenCalledWith('st_1', undefined);
        });
        expect(
            await screen.findByText('Тестову наклейку відправлено на /dev/usb/lp0'),
        ).toBeInTheDocument();
    });

    it('a Godex the PC reported is one press from printing — the table and the roll, nothing typed', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(stationPcPrinters({ printers: [], new_printers: [stationDevice({ id: 9 })] })),
        );
        vi.mocked(devicesApi.attach).mockResolvedValue({
            printer_code: 'st_1',
            printer_label: 'Принтер столу «Складання 1»',
            adopted: false,
        });
        renderCard();
        const user = userEvent.setup();

        expect(await screen.findByText('Новий принтер: Godex G500')).toBeInTheDocument();
        expect(screen.getByText('195f:0001 · серійний 254607F6')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Прикріпити' }));

        const dialog = await screen.findByRole('dialog', { name: /Прикріпити принтер з ПК/ });
        // The badge roll the owner chose for the unit label («М-14»), untouched.
        expect(within(dialog).getByLabelText('Рулон')).toHaveValue('30x20');
        await user.selectOptions(await within(dialog).findByLabelText('Стіл'), '1');
        await user.click(within(dialog).getByRole('button', { name: 'Прикріпити до столу' }));

        await waitFor(() => expect(devicesApi.attach).toHaveBeenCalledWith(9, 1, '30x20'));
    });

    it('offers only switched-on assembly tables, free ones first, a busy one named with its printer', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(stationPcPrinters({ printers: [], new_printers: [stationDevice()] })),
        );
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            assemblyTable({
                id: 2,
                code: '1_3',
                label_uk: 'Складання 2',
                printer_id: 4,
                printer_label: 'Принтер столу «Складання 2»',
            }),
            assemblyTable(),
            assemblyTable({
                id: 3,
                code: '2_1',
                label_uk: 'Зварювання 1',
                station_kind: 'welding',
            }),
            assemblyTable({ id: 5, code: '1_9', label_uk: 'Складання 9', is_active: false }),
        ]);
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Прикріпити' }));
        const picker = await screen.findByLabelText('Стіл');

        expect(
            within(picker)
                .getAllByRole('option')
                .map((option) => option.textContent),
        ).toEqual([
            'Оберіть стіл',
            'Складання 1 (1_2)',
            'Складання 2 (1_3) — зараз «Принтер столу «Складання 2»»',
        ]);
    });

    it('reads the server refusal in the dialog, where the choice was made', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(stationPcPrinters({ printers: [], new_printers: [stationDevice()] })),
        );
        vi.mocked(devicesApi.attach).mockRejectedValue(
            new Error('У столу «Складання 1» уже є принтер «Принтер столу «Складання 1»».'),
        );
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Прикріпити' }));
        const dialog = await screen.findByRole('dialog');
        await user.selectOptions(await within(dialog).findByLabelText('Стіл'), '1');
        await user.click(within(dialog).getByRole('button', { name: 'Прикріпити до столу' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(/уже є принтер/);
    });

    it('calls a MOCK card a danger, with the repair, instead of a printer that works', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(
                stationPcPrinters({
                    printers: [stationCard({ state: 'agent_mock', serial: null })],
                }),
            ),
        );
        renderCard();

        expect(
            await screen.findByText('емуляція (MOCK) — етикетки не друкуються'),
        ).toBeInTheDocument();
        expect(screen.getByText(/ПК столу налаштовано на MOCK/)).toBeInTheDocument();
    });

    it('a silent PC says since when, and offers no test print', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(
                stationPcPrinters({
                    state: 'offline',
                    last_seen_at: '2026-09-27T09:12:00+03:00',
                    printers: [stationCard({ state: 'agent_offline' })],
                }),
            ),
        );
        renderCard();

        expect(await screen.findByText(/^не на зв'язку з /)).toBeInTheDocument();
        expect(screen.getByText(/Перевірте, чи увімкнений ПК/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Тестовий друк' })).toBeNull();
    });

    it('a revoked PC offers registration again, no revoke and no attach', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(
                stationPcPrinters({
                    state: 'revoked',
                    revoked_at: '2026-09-27T09:40:00+03:00',
                    revoked_by_name: 'Тест Директор',
                    new_printers: [stationDevice()],
                }),
            ),
        );
        renderCard();

        expect(
            await screen.findByRole('button', { name: 'Зареєструвати знову' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Відкликати' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Прикріпити' })).toBeNull();
    });

    it('asks before revoking, and names the table that stops printing', async () => {
        vi.mocked(staffApi.revokePrintAgent).mockResolvedValue({ status: 'success' });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Відкликати' }));

        const dialog = await screen.findByRole('dialog', { name: /Відкликати ПК «Збирання 1»/ });
        expect(dialog).toHaveTextContent('Стіл «Складання 1» одразу перестане друкувати етикетки');
        expect(staffApi.revokePrintAgent).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Відкликати' }));
        await waitFor(() => expect(staffApi.revokePrintAgent).toHaveBeenCalledWith(1));
    });

    it('adds a PC with no printer, and shows the one line that installs it', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(page());
        vi.mocked(devicesApi.addPc).mockResolvedValue({
            agent_id: 7,
            enrollment_code: 'QW9T-4RM2',
            expires_in_minutes: 15,
        });
        renderCard();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Додати ПК/ }));
        await user.type(screen.getByLabelText('Назва ПК на сайті'), 'Збирання 2');
        await user.click(screen.getByRole('button', { name: 'Видати код реєстрації' }));

        await waitFor(() => expect(devicesApi.addPc).toHaveBeenCalledWith('Збирання 2'));
        expect(await screen.findByText('QW9T-4RM2')).toBeInTheDocument();
        expect(
            screen.getByText('sudo bash /tmp/prometheya-agent-install/bootstrap.sh QW9T-4RM2'),
        ).toBeInTheDocument();
    });

    it('a PC with an agent 1.0 and no printer is told to update, not that nothing is plugged in', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(
            page(stationPcPrinters({ agent_version: '1.0', reports_devices: false, printers: [] })),
        );
        renderCard();

        expect(
            await screen.findByText(/Агент 1\.0 не повідомляє про нові принтери/),
        ).toBeInTheDocument();
    });

    it('says plainly when no PC is registered, and where labels print meanwhile', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue(page());
        renderCard();

        expect(await screen.findByText(/Жоден ПК столу ще не зареєстровано/)).toBeInTheDocument();
    });

    it('lists a card that points at no PC, so it is not forgotten', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue({
            pcs: [],
            cards_without_pc: [
                {
                    code: 'st_2',
                    label_uk: 'Принтер столу «Складання 2»',
                    workplaces: [{ code: '1_3', label_uk: 'Складання 2' }],
                },
            ],
        });
        renderCard();

        expect(await screen.findByText('Картки без ПК')).toBeInTheDocument();
        expect(screen.getByText('Принтер столу «Складання 2»')).toBeInTheDocument();
    });
});
