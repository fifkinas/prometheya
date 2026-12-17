import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DevicesTab from './DevicesTab';
import { ApiError } from '@/api/client';
import { devicesApi, type DevicesPage, type StationTablet } from '@/api/devices.api';
import { productionApi } from '@/api/production.api';
import { staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { assemblyTable, stationCard, stationDevice, stationPc } from '@/test/stationPcs';

/**
 * «Пристрої» («С-3»): the owner's panel of 19.09 — every PC, everything on it,
 * renamed where it stands.
 *
 * What is pinned: a PC's devices are what its agent said and nothing more, so
 * an agent 1.0 says it cannot tell rather than drawing an empty PC; a vanished
 * scanner reads as a fault and a vanished keyboard does not; «Це сканер» is the
 * one correction the kernel cannot make itself; and a rename happens in the
 * row, with Escape putting the old name back.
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
        devicesApi: {
            getDevices: vi.fn(),
            getPhones: vi.fn(),
            getLoginsNotFromPlant: vi.fn(),
            addPc: vi.fn(),
            renamePc: vi.fn(),
            forgetPc: vi.fn(),
            renameDevice: vi.fn(),
            setDeviceKind: vi.fn(),
            forgetDevice: vi.fn(),
            attach: vi.fn(),
            sendCommand: vi.fn(),
            renameTablet: vi.fn(),
            setTabletScanner: vi.fn(),
            sendTabletCommand: vi.fn(),
            moveTablet: vi.fn(),
            forgetTablet: vi.fn(),
            getTouches: vi.fn(),
            bindPage: vi.fn(),
            getTabletScreens: vi.fn(),
            getTabletPin: vi.fn(),
        },
    };
});

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        // The table picker («Я-21») reads the tables with what stands on them;
        // refused here, it offers the tables this page already knows.
        productionApi: {
            ...actual.productionApi,
            getWorkplaces: vi.fn(),
            getTableDevices: vi.fn(() => Promise.reject(new Error('not in this file'))),
        },
    };
});

vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn(() => false) }));

function renderTab(onOpenPrinters?: () => void) {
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
    return { queryClient, ...render(<DevicesTab onOpenPrinters={onOpenPrinters} />, { wrapper }) };
}

const EMPTY_SERVER: DevicesPage['server'] = { printers: [], attached_unbound: [] };

/** Station-1 as it stands: an attached Godex, a keyboard-class scanner, a monitor. */
const STATION_1 = stationPc({
    devices: [
        stationDevice({
            printer: {
                code: 'st_1',
                label_uk: 'Принтер столу «Складання 1»',
                workplaces: [{ code: '1_2', label_uk: 'Складання 1' }],
            },
        }),
        stationDevice({
            id: 12,
            kind: 'hid',
            name: 'Honeywell Voyager',
            manufacturer: 'Honeywell',
            product: 'Voyager',
            vendor_id: '0c2e',
            product_id: '0b61',
            serial: null,
            bus_path: '1-1.4',
        }),
        stationDevice({
            id: 13,
            kind: 'display',
            name: 'Монітор HDMI-A-1',
            manufacturer: null,
            product: '1920x1080',
            vendor_id: null,
            product_id: null,
            serial: null,
            bus_path: 'HDMI-A-1',
        }),
    ],
});

const page = (over: Partial<DevicesPage> = {}): DevicesPage => ({
    server: EMPTY_SERVER,
    pcs: [STATION_1],
    cards_without_pc: [],
    tablets: [],
    ...over,
});

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.getDevices).mockResolvedValue(page());
    vi.mocked(devicesApi.getPhones).mockResolvedValue({
        status: 'success',
        requests: [],
        phones: [],
    });
    vi.mocked(devicesApi.getLoginsNotFromPlant).mockResolvedValue({
        days: 14,
        plant_known: true,
        truncated: false,
        logins: [],
    });
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([assemblyTable()]);
    vi.mocked(devicesApi.renameDevice).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.renamePc).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.setDeviceKind).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.forgetDevice).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.forgetPc).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.sendCommand).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.renameTablet).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.setTabletScanner).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.sendTabletCommand).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.moveTablet).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.forgetTablet).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.getTouches).mockResolvedValue([]);
    vi.mocked(devicesApi.getTabletScreens).mockResolvedValue({
        by_schedule: true,
        on_at: '07:00',
        off_at: '19:00',
        weekdays: 63,
        override: null,
        override_until: null,
        want: 'on',
        until: '2026-10-03T19:00:00+03:00',
        line: 'Увімкнені до 19:00',
        working_now: true,
        updated_by_name: null,
        updated_at: null,
        reach: { seated: 0, online: 0, can_light: 0, can_darken: 0 },
    });
    vi.mocked(devicesApi.getTabletPin).mockResolvedValue({
        set: false,
        set_at: null,
        set_by_name: null,
    });
});

/** The assembly tablet of the pilot, in Fully, charging. */
function tablet(over: Partial<StationTablet> = {}): StationTablet {
    return {
        id: 7,
        device_id: 'a1b2c3d4e5f60718',
        name: 'SM-X230',
        label_uk: '',
        model: 'SM-X230',
        app: 'Fully 1.56',
        battery: 82,
        plugged: true,
        not_charging: false,
        unplugged_since: null,
        address: '192.168.0.140',
        workplace: { code: '1_1', label_uk: 'Збирання 1' },
        state: 'online',
        first_seen_at: '2026-10-03T06:00:00+03:00',
        last_seen_at: '2026-10-03T09:59:30+03:00',
        command: null,
        pilot: null,
        ...over,
    };
}

describe('DevicesTab', () => {
    it('shows the PC, its facts, its card and everything plugged into it', async () => {
        renderTab();

        expect(await screen.findByText('Збирання 1')).toBeInTheDocument();
        expect(screen.getByText("на зв'язку")).toBeInTheDocument();
        expect(screen.getByText('station-1')).toBeInTheDocument();
        expect(screen.getByText('192.168.0.245')).toBeInTheDocument();
        expect(screen.getByText('працює 3 дн 4 год')).toBeInTheDocument();
        expect(screen.getByText('стіл «Складання 1» · екран відкритий')).toBeInTheDocument();

        const devices = screen.getByRole('region', { name: 'Пристрої ПК Збирання 1' });
        expect(within(devices).getByText('клавіатура або сканер')).toBeInTheDocument();
        expect(within(devices).getByText('монітор')).toBeInTheDocument();
        expect(
            within(devices).getByText('порт 1-1.4 - без серійного номера, упізнається за портом', {
                exact: false,
            }),
        ).toBeInTheDocument();
        expect(
            within(devices).getByText('картка «Принтер столу «Складання 1»» (st_1)'),
        ).toBeInTheDocument();
    });

    it('refetches on the «devices» push only, and polls as the fallback', async () => {
        renderTab();

        await screen.findByText('Збирання 1');
        expect(useDashboardChannel).toHaveBeenCalledWith(
            ['staff', 'printers', 'devices'],
            true,
            'devices',
        );
    });

    it('says plainly when no PC is registered', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(page({ pcs: [] }));
        renderTab();

        expect(await screen.findByText(/Жоден ПК столу ще не зареєстровано/)).toBeInTheDocument();
        expect(screen.getByText(/До сервера не підключено жодного принтера/)).toBeInTheDocument();
    });

    it('an agent 1.0 says it cannot tell, instead of an empty PC', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ pcs: [stationPc({ agent_version: '1.0', reports_devices: false })] }),
        );
        renderTab();

        expect(
            await screen.findByText(/Агент 1\.0 не повідомляє про пристрої/),
        ).toBeInTheDocument();
        expect(
            screen.getByText('агент 1.0: звітує лише про принтер - оновіть до 1.1'),
        ).toBeInTheDocument();
    });

    it('a vanished scanner is a fault, a vanished keyboard is a note', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        devices: [
                            stationDevice({
                                id: 21,
                                kind: 'scanner',
                                name: 'Сканер столу',
                                present: false,
                                absent_since: '2026-09-26T14:32:00+03:00',
                            }),
                            stationDevice({
                                id: 22,
                                kind: 'hid',
                                name: 'Клавіатура офісна',
                                present: false,
                                absent_since: '2026-09-26T15:00:00+03:00',
                            }),
                        ],
                    }),
                ],
            }),
        );
        renderTab();

        const [scanner, keyboard] = await screen.findAllByText(/^відсутній з /);
        expect(scanner).toHaveClass('text-danger');
        expect(keyboard).not.toHaveClass('text-danger');
        // Absent and on no card: the one thing left to do is forget it.
        expect(screen.getAllByRole('button', { name: 'Забути' })).toHaveLength(2);
    });

    it('«Це сканер» teaches the kind once', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Це сканер' }));

        await waitFor(() => expect(devicesApi.setDeviceKind).toHaveBeenCalledWith(12, 'scanner'));
    });

    it('renames a device where it stands: Enter saves, Escape puts the old name back', async () => {
        renderTab();
        const user = userEvent.setup();
        const devices = await screen.findByRole('region', { name: 'Пристрої ПК Збирання 1' });

        const [, scannerRename] = within(devices).getAllByRole('button', { name: 'Перейменувати' });
        await user.click(scannerRename!);
        const field = screen.getByLabelText('Назва пристрою Honeywell Voyager');
        await user.type(field, 'Сканер столу 1{Escape}');
        expect(screen.queryByLabelText('Назва пристрою Honeywell Voyager')).toBeNull();
        expect(devicesApi.renameDevice).not.toHaveBeenCalled();

        await user.click(within(devices).getAllByRole('button', { name: 'Перейменувати' })[1]!);
        await user.type(
            screen.getByLabelText('Назва пристрою Honeywell Voyager'),
            'Сканер столу 1{Enter}',
        );
        await waitFor(() =>
            expect(devicesApi.renameDevice).toHaveBeenCalledWith(12, 'Сканер столу 1'),
        );
    });

    it('a refused rename keeps the field and shows the server sentence under it', async () => {
        vi.mocked(devicesApi.renamePc).mockRejectedValue(new Error('Назва ПК - до 80 символів.'));
        renderTab();
        const user = userEvent.setup();

        await screen.findByText('Збирання 1');
        await user.click(screen.getAllByRole('button', { name: 'Перейменувати' })[0]!);
        await user.type(screen.getByLabelText('Назва ПК Збирання 1'), ' новий{Enter}');

        expect(await screen.findByText('Назва ПК - до 80 символів.')).toBeInTheDocument();
        expect(screen.getByLabelText('Назва ПК Збирання 1')).toBeInTheDocument();
    });

    it('«Прикріпити» on a new Godex opens the choice of table and roll', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ pcs: [stationPc({ printers: [], devices: [stationDevice({ id: 31 })] })] }),
        );
        vi.mocked(devicesApi.attach).mockResolvedValue({
            printer_code: 'st_1',
            printer_label: 'Принтер столу «Складання 1»',
            adopted: true,
        });
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Прикріпити' }));
        const dialog = await screen.findByRole('dialog', {
            name: 'Прикріпити принтер з ПК «Збирання 1»',
        });
        await user.selectOptions(await within(dialog).findByLabelText('Стіл'), '1');
        await user.selectOptions(within(dialog).getByLabelText('Рулон'), '58x40');
        await user.click(within(dialog).getByRole('button', { name: 'Прикріпити до столу' }));

        await waitFor(() => expect(devicesApi.attach).toHaveBeenCalledWith(31, 1, '58x40'));
        expect(await screen.findByText(/Принтер зайняв наявну картку/)).toBeInTheDocument();
    });

    it('forgets a revoked PC with no printer only after the confirm', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        state: 'revoked',
                        revoked_at: '2026-09-27T09:40:00+03:00',
                        revoked_by_name: 'Тест Директор',
                        printers: [],
                    }),
                ],
            }),
        );
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Забути ПК' }));
        const dialog = await screen.findByRole('dialog', { name: 'Забути ПК «Збирання 1»?' });
        expect(devicesApi.forgetPc).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Забути ПК' }));
        await waitFor(() => expect(devicesApi.forgetPc).toHaveBeenCalledWith(1));
    });

    it('does not offer to forget a PC that still carries a printer card', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ pcs: [stationPc({ state: 'revoked', printers: [stationCard()] })] }),
        );
        renderTab();

        expect(
            await screen.findByRole('button', { name: 'Зареєструвати знову' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Забути ПК' })).toBeNull();
    });

    it('asks before forgetting a device only when a given name would be lost', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        devices: [
                            stationDevice({
                                id: 41,
                                kind: 'scanner',
                                label_uk: 'Сканер столу 1',
                                name: 'Сканер столу 1',
                                present: false,
                                absent_since: '2026-09-26T14:32:00+03:00',
                            }),
                        ],
                    }),
                ],
            }),
        );
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Забути' }));
        const dialog = await screen.findByRole('dialog', { name: 'Забути «Сканер столу 1»?' });
        await user.click(within(dialog).getByRole('button', { name: 'Забути' }));

        await waitFor(() => expect(devicesApi.forgetDevice).toHaveBeenCalledWith(41));
    });

    it('names the server printers and the Godex no card describes', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                server: {
                    printers: [
                        {
                            code: 'people',
                            label_uk: 'Наклейки працівників',
                            is_active: true,
                            usb_serial: '250207F4',
                            state: 'mock',
                            device: 'MOCK',
                        },
                    ],
                    attached_unbound: [{ serial: '99X1', dev_path: '/dev/usb/lp1' }],
                },
                pcs: [],
            }),
        );
        renderTab();

        expect(await screen.findByText('Наклейки працівників')).toBeInTheDocument();
        expect(screen.getByText('емуляція (MOCK)')).toBeInTheDocument();
        expect(screen.getByText('Принтер без картки')).toBeInTheDocument();
        expect(screen.getByText('серійний 99X1, /dev/usb/lp1')).toBeInTheDocument();
    });

    it('sends «Додати ПК» to «Принтери», the one place it lives (R3)', async () => {
        const onOpenPrinters = vi.fn();
        renderTab(onOpenPrinters);
        const user = userEvent.setup();

        expect(await screen.findByText('Пристрої цеху')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Додати ПК/ })).not.toBeInTheDocument();
        expect(
            screen.getByText('Новий ПК столу і принтер без картки додають у «Принтери».'),
        ).toBeInTheDocument();

        await user.click(screen.getAllByRole('button', { name: 'Відкрити «Принтери»' })[0]!);
        expect(onOpenPrinters).toHaveBeenCalledTimes(1);
        expect(devicesApi.addPc).not.toHaveBeenCalled();
    });

    it('draws no way to «Принтери» for a session that does not open it', async () => {
        renderTab();

        expect(await screen.findByText('Пристрої цеху')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відкрити «Принтери»' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Додати ПК/ })).not.toBeInTheDocument();
    });

    it('a new code for a PC is drawn under that PC', async () => {
        vi.mocked(staffApi.newEnrollmentCode).mockResolvedValue({
            agent_id: 1,
            enrollment_code: 'AB3K-7XQ2',
            expires_in_minutes: 15,
        });
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Новий код' }));

        expect(await screen.findByText('AB3K-7XQ2')).toBeInTheDocument();
        expect(
            screen.getByText('sudo -u printagent prometheya-agent enroll AB3K-7XQ2'),
        ).toBeInTheDocument();
    });

    it('a failed read of the page leaves «Не з заводу», which has its own', async () => {
        vi.mocked(devicesApi.getDevices).mockRejectedValue(new Error("Немає зв'язку із сервером."));
        renderTab();

        await screen.findByRole('alert');
        expect(await screen.findByText('За 14 днів таких входів не було.')).toBeInTheDocument();
    });

    it('an error loading the page names what failed and offers to try again', async () => {
        vi.mocked(devicesApi.getDevices).mockRejectedValueOnce(
            new Error("Немає зв'язку із сервером."),
        );
        renderTab();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            "Список пристроїв не завантажився: Немає зв'язку із сервером.",
        );

        await userEvent.click(screen.getByRole('button', { name: 'Завантажити ще раз' }));

        expect(await screen.findByText('Збирання 1')).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('a failed poll keeps the PCs it could not replace, and says so', async () => {
        const { queryClient } = renderTab();
        await screen.findByText('Збирання 1');

        vi.mocked(devicesApi.getDevices).mockRejectedValue(new Error("Немає зв'язку із сервером."));
        await queryClient.refetchQueries({ queryKey: staffKeys.devices() });

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('Список пристроїв не оновився, показано останній');
        expect(screen.getByText('Збирання 1')).toBeInTheDocument();
        // In the first card: the rows it speaks for can run far below the first screen.
        expect(
            alert.compareDocumentPosition(screen.getByText('Телефони людей')) &
                Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
    });
});

/**
 * Today's refused scans («СК-2»): a line under the PC or the tablet whose table
 * turned a scan away, nothing under a quiet one, and a Redis that cannot answer
 * said once instead of drawn as a zero.
 */
describe('DevicesTab — refused scans', () => {
    const refused = (total: number, by_reason: Record<string, number>) => ({
        available: true as const,
        total,
        by_reason,
    });

    it('a tablet whose table refused scans says how many and why', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ tablets: [tablet({ refusals: refused(4, { duplicate: 3, badge: 1 }) })] }),
        );
        renderTab();

        const list = await screen.findByRole('list', { name: 'Відмови сканування сьогодні' });
        expect(list).toHaveTextContent('відмов сьогодні: 4 - дублікат 3, бейдж не діє 1');
    });

    it('a quiet table and an older server draw nothing', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                tablets: [
                    tablet({ refusals: refused(0, {}) }),
                    tablet({ id: 8, device_id: 'f0e1d2c3b4a59687' }),
                ],
            }),
        );
        renderTab();

        await screen.findByText('station-1');
        expect(
            screen.queryByRole('list', { name: 'Відмови сканування сьогодні' }),
        ).not.toBeInTheDocument();
    });

    it('a PC showing two tables names the table on each line and says Redis is down once', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        kiosk_units: [
                            {
                                code: '1_2',
                                label_uk: 'Складання 1',
                                refusals: refused(2, { stage: 2 }),
                            },
                            {
                                code: '1_3',
                                label_uk: 'Складання 2',
                                refusals: { available: false },
                            },
                        ],
                    }),
                ],
            }),
        );
        renderTab();

        const list = await screen.findByRole('list', { name: 'Відмови сканування сьогодні' });
        const items = within(list).getAllByRole('listitem');
        expect(items.map((item) => item.textContent)).toEqual([
            '«Складання 1»: відмов сьогодні: 2 - не той етап 2',
            'Відмови не прочитано: лічильник (Redis) не відповідає. Сканування працюють як завжди.',
        ]);
    });
});

/**
 * «Перезапустити екран» and «Перезавантажити ПК» («С-4»): offered only where the
 * PC can take them, asked about with the table named, and answered on the PC's
 * own line — never by a toast that fades and leaves nothing behind.
 */
describe('DevicesTab — the two acts from the site', () => {
    it('restarts the screen only after a confirm that names the table and what keeps working', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Перезапустити екран' }));
        const dialog = await screen.findByRole('dialog', {
            name: 'Перезапустити екран ПК «Збирання 1»?',
        });
        expect(dialog).toHaveTextContent(
            'Стіл «Складання 1» не скануватиме близько хвилини: браузер столу закриється і відкриється знову. Друк етикеток триває.',
        );
        expect(devicesApi.sendCommand).not.toHaveBeenCalled();

        await user.click(within(dialog).getByRole('button', { name: 'Перезапустити екран' }));
        await waitFor(() =>
            expect(devicesApi.sendCommand).toHaveBeenCalledWith(1, 'restart_kiosk'),
        );
    });

    it('a reboot says the table stops scanning and printing', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Перезавантажити ПК' }));
        const dialog = await screen.findByRole('dialog', {
            name: 'Перезавантажити ПК «Збирання 1»?',
        });
        expect(dialog).toHaveTextContent(
            'Поки він завантажується, стіл «Складання 1» не працює - ні сканування, ні етикеток.',
        );

        await user.click(within(dialog).getByRole('button', { name: 'Перезавантажити ПК' }));
        await waitFor(() => expect(devicesApi.sendCommand).toHaveBeenCalledWith(1, 'reboot'));
    });

    it('offers neither to a PC that is silent or runs agent 1.0, and no restart without a screen', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({ agent_id: 1, name: 'Мовчить', state: 'offline' }),
                    stationPc({
                        agent_id: 2,
                        name: 'Старий',
                        agent_version: '1.0',
                        reports_devices: false,
                    }),
                    stationPc({ agent_id: 3, name: 'Без екрана', kiosk_units: [] }),
                ],
            }),
        );
        renderTab();

        const blind = await screen.findByRole('region', { name: 'Пристрої ПК Без екрана' });
        expect(blind).toBeInTheDocument();
        expect(screen.getAllByRole('button', { name: 'Перезавантажити ПК' })).toHaveLength(1);
        expect(
            screen.queryByRole('button', { name: 'Перезапустити екран' }),
        ).not.toBeInTheDocument();
    });

    it('a command on its way disables both and says so under the PC', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        command: {
                            kind: 'reboot',
                            status: 'sent',
                            sent_at: '2026-09-27T10:05:00+03:00',
                            sent_by: 'Тест Директор',
                            answered_at: null,
                            error: '',
                        },
                    }),
                ],
            }),
        );
        renderTab();

        expect(await screen.findByRole('status')).toHaveTextContent(
            '«Перезавантажити ПК» (Тест Директор, 27.09 о 10:05): надіслано, чекаємо, поки ПК забере команду',
        );
        expect(screen.getByRole('button', { name: 'Перезапустити екран' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Перезавантажити ПК' })).toBeDisabled();
    });

    it('the PC’s refusal is read in its own words', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({
                pcs: [
                    stationPc({
                        command: {
                            kind: 'restart_kiosk',
                            status: 'failed',
                            sent_at: '2026-09-27T10:05:00+03:00',
                            sent_by: 'Тест Директор',
                            answered_at: '2026-09-27T10:05:03+03:00',
                            error: 'Interactive authentication required.',
                        },
                    }),
                ],
            }),
        );
        renderTab();

        const line = await screen.findByRole('status');
        expect(line).toHaveTextContent('ПК відмовив - Interactive authentication required.');
        expect(screen.getByRole('button', { name: 'Перезапустити екран' })).toBeEnabled();
    });

    it('a refusal from the server — a print in flight — is its sentence', async () => {
        vi.mocked(devicesApi.sendCommand).mockRejectedValue(
            new Error(
                'На ПК «Збирання 1» триває друк: 2 етикетки у черзі. Спробуйте, коли друк закінчиться.',
            ),
        );
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Перезавантажити ПК' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Перезавантажити ПК' }));

        expect(
            await screen.findByText(
                'На ПК «Збирання 1» триває друк: 2 етикетки у черзі. Спробуйте, коли друк закінчиться.',
            ),
        ).toBeInTheDocument();
    });

    describe('the tablet goes on a table from here («СК-38»)', () => {
        const TABLES = [
            { code: '1_1', label_uk: 'Збирання 1' },
            { code: 'w1_0', label_uk: 'Зварювання 1' },
        ];

        it('a tablet with no table reads so and offers «Поставити на стіл…»', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [tablet({ workplace: null, kiosk_id: 'abc123xyz' })],
                    tables: TABLES,
                }),
            );
            const user = userEvent.setup();
            renderTab();

            expect(await screen.findByText('ще не закріплений за столом')).toBeInTheDocument();
            expect(screen.getByText('Пристрій abc123')).toBeInTheDocument();
            await user.click(screen.getByRole('combobox', { name: 'Поставити на стіл…' }));
            const list = screen.getByRole('listbox', { name: 'Поставити на стіл…' });
            expect(
                within(list).getByRole('option', { name: /1_1 · Збирання 1/ }),
            ).toBeInTheDocument();
            expect(
                within(list).getByRole('option', { name: /w1_0 · Зварювання 1/ }),
            ).toBeInTheDocument();
        });

        it('a seated tablet moves to another table, naming the identity the row showed', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({ tablets: [tablet({ kiosk_id: 'abc123xyz' })], tables: TABLES }),
            );
            const user = userEvent.setup();
            renderTab();

            const field = await screen.findByRole('combobox', { name: 'Перенести на стіл…' });
            await user.click(field);
            // The table it stands at is offered greyed, with the reason.
            const list = screen.getByRole('listbox', { name: 'Перенести на стіл…' });
            expect(within(list).getByRole('option', { name: /1_1 · Збирання 1/ })).toHaveAttribute(
                'aria-disabled',
                'true',
            );
            await user.type(field, 'w10');
            await user.click(screen.getByRole('option', { name: /w1_0 · Зварювання 1/ }));

            await waitFor(() =>
                expect(devicesApi.moveTablet).toHaveBeenCalledWith(7, 'w1_0', 'abc123xyz'),
            );
            await waitFor(() =>
                expect(screen.getByRole('combobox', { name: 'Перенести на стіл…' })).toHaveValue(
                    '',
                ),
            );
        });

        it('a refused move says the server sentence and keeps the text', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({ tablets: [tablet({ kiosk_id: 'abc123xyz' })], tables: TABLES }),
            );
            vi.mocked(devicesApi.moveTablet).mockRejectedValue(
                new ApiError(409, {
                    detail: 'Спершу звільніть стіл «Зварювання 1», потім переносьте планшет.',
                }),
            );
            const user = userEvent.setup();
            renderTab();

            const field = await screen.findByRole('combobox', { name: 'Перенести на стіл…' });
            await user.type(field, 'w10');
            await user.click(screen.getByRole('option', { name: /w1_0 · Зварювання 1/ }));

            expect(
                await screen.findByText(
                    'Спершу звільніть стіл «Зварювання 1», потім переносьте планшет.',
                ),
            ).toBeInTheDocument();
            expect(screen.getByRole('combobox', { name: 'Перенести на стіл…' })).toHaveValue('w10');
        });

        it('says where a move is going, and offers nothing while it is on its way', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            command: {
                                kind: 'move_table',
                                status: 'sent',
                                sent_at: '2026-11-05T10:00:00+02:00',
                                sent_by: 'Іваненко Іван',
                                answered_at: null,
                                error: '',
                                to_label: 'Зварювання 1',
                            },
                        }),
                    ],
                    tables: TABLES,
                }),
            );
            renderTab();

            expect(
                await screen.findByText(/«Перенести на стіл «Зварювання 1»».*надіслано/),
            ).toBeInTheDocument();
            expect(screen.getByLabelText('Перенести на стіл…')).toBeDisabled();
            expect(screen.queryByRole('combobox', { name: 'Перенести на стіл…' })).toBeNull();
        });

        it('a tablet off the line offers no move', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({ tablets: [tablet({ state: 'offline' })], tables: TABLES }),
            );
            renderTab();

            await screen.findByRole('button', { name: 'Забути' });
            expect(screen.queryByLabelText('Перенести на стіл…')).toBeNull();
        });
    });

    describe('the tablets («Т-2b»)', () => {
        it('says plainly when no tablet has opened a station page', async () => {
            renderTab();
            expect(
                await screen.findByText('Жоден планшет ще не відкривав сторінку столу.'),
            ).toBeInTheDocument();
        });

        it('shows the table, the charge and the browser of a tablet on the line', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(page({ tablets: [tablet()] }));
            renderTab();
            expect(await screen.findByText('показує стіл «Збирання 1»')).toBeInTheDocument();
            expect(screen.getByText('заряд 82 %, заряджається')).toBeInTheDocument();
            expect(screen.getByText('SM-X230 · Fully 1.56 · 192.168.0.140')).toBeInTheDocument();
            expect(
                screen.getByRole('button', { name: 'Перезавантажити планшет' }),
            ).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Забути' })).not.toBeInTheDocument();
        });

        it('a tablet that stopped charging is a fault with its errand', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            battery: 34,
                            plugged: false,
                            not_charging: true,
                            unplugged_since: '2026-10-03T09:12:00+03:00',
                        }),
                    ],
                }),
            );
            renderTab();
            const line = await screen.findByText(/заряд 34 % · не заряджається з/);
            expect(line).toHaveClass('text-danger');
            expect(
                screen.getByText('Перевірте кабель живлення в боксі і зарядний блок.'),
            ).toBeInTheDocument();
        });

        it('reloads the page only after a confirm that names the table', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(page({ tablets: [tablet()] }));
            renderTab();
            const user = userEvent.setup();

            await user.click(await screen.findByRole('button', { name: 'Перезапустити сторінку' }));
            const dialog = await screen.findByRole('dialog', {
                name: 'Перезапустити сторінку на планшеті «SM-X230»?',
            });
            expect(dialog).toHaveTextContent(
                'стіл «Збирання 1» не відповідатиме близько десяти секунд',
            );
            expect(devicesApi.sendTabletCommand).not.toHaveBeenCalled();

            await user.click(
                within(dialog).getByRole('button', { name: 'Перезапустити сторінку' }),
            );
            await waitFor(() =>
                expect(devicesApi.sendTabletCommand).toHaveBeenCalledWith(7, 'reload_page'),
            );
        });

        it('offers no reboot outside Fully, and only «Забути» to a silent tablet', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({ app: 'браузер' }),
                        tablet({
                            id: 8,
                            device_id: 'f0e1d2c3b4a59687',
                            name: 'Планшет пайки',
                            label_uk: 'Планшет пайки',
                            state: 'offline',
                            workplace: { code: '3_1', label_uk: 'Паяння 1' },
                        }),
                    ],
                }),
            );
            renderTab();
            const user = userEvent.setup();

            expect(
                await screen.findByRole('button', { name: 'Перезапустити сторінку' }),
            ).toBeInTheDocument();
            expect(
                screen.queryByRole('button', { name: 'Перезавантажити планшет' }),
            ).not.toBeInTheDocument();
            expect(screen.getByText(/не на зв'язку з/)).toBeInTheDocument();

            await user.click(screen.getByRole('button', { name: 'Забути' }));
            const dialog = await screen.findByRole('dialog', {
                name: 'Забути планшет «Планшет пайки»?',
            });
            await user.click(within(dialog).getByRole('button', { name: 'Забути' }));
            await waitFor(() => expect(devicesApi.forgetTablet).toHaveBeenCalledWith(8));
        });

        it('draws the pilot’s three numbers for today («СК-3»)', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            pilot: {
                                available: true,
                                beats: {
                                    received: 477,
                                    missed: 3,
                                    first_at: '2026-10-03T05:00:00Z',
                                    last_at: '2026-10-03T13:00:00Z',
                                    first_battery: 100,
                                    first_battery_at: '2026-10-03T05:00:00Z',
                                    last_battery: 87,
                                    last_battery_at: '2026-10-03T13:00:00Z',
                                    min_battery: 85,
                                },
                                bursts: {
                                    count: 142,
                                    good: 140,
                                    recent: 10,
                                    recent_good: 10,
                                    slowest_gap_ms: 64,
                                    not_whole: 1,
                                },
                            },
                        }),
                    ],
                }),
            );
            renderTab();
            const block = await screen.findByRole('region', {
                name: 'Замір пілоту за сьогодні: SM-X230',
            });
            expect(block).toHaveTextContent(
                'Останні 10 сканів цілі й швидші за 120 мс: так · сьогодні 140 з 142 · найповільніша пауза 64 мс · не впізнано кодів: 1',
            );
            expect(block).toHaveTextContent('Заряд: 100 % о 08:00 → 87 % о 16:00 · найменше 85 %');
            expect(block).toHaveTextContent(
                "Зв'язок: пропущено 3 з 480 щохвилинних сигналів з 08:00",
            );
        });

        it('a failed measure is red, and a dead store says so instead of zeros', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            pilot: {
                                available: true,
                                beats: null,
                                bursts: {
                                    count: 12,
                                    good: 11,
                                    recent: 10,
                                    recent_good: 9,
                                    slowest_gap_ms: 210,
                                    not_whole: 0,
                                },
                            },
                        }),
                        tablet({
                            id: 8,
                            device_id: 'f0e1d2c3b4a59687',
                            name: 'Планшет пайки',
                            pilot: { available: false },
                        }),
                    ],
                }),
            );
            renderTab();
            const verdict = await screen.findByText(
                /Останні 10 сканів цілі й швидші за 120 мс: ні - 9 з 10/,
            );
            expect(verdict).toHaveClass('text-danger');
            expect(
                screen.getByText('Сигналів від планшета сьогодні ще не було.'),
            ).toBeInTheDocument();
            expect(screen.getByText(/Замір пілоту недоступний/)).toBeInTheDocument();
        });

        it('a dead store falls back to the two numbers the row keeps («СК-4»)', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            pilot: { available: false },
                            battery_min_today: 71,
                            beats_missed_today: 4,
                        }),
                    ],
                }),
            );
            renderTab();
            const block = await screen.findByRole('region', {
                name: 'Замір пілоту за сьогодні: SM-X230',
            });
            expect(block).toHaveTextContent(
                'Повний замір зараз недоступний - нижче те, що сервер зберіг у рядку планшета за сьогодні.',
            );
            expect(block).toHaveTextContent('Заряд: найменше 71 %');
            expect(block).toHaveTextContent("Зв'язок: пропущено 4 щохвилинні сигнали");
            expect(screen.queryByText(/Замір пілоту недоступний/)).not.toBeInTheDocument();
        });

        it('the scanner is written down where it stands and cleared the same way («СК-4»)', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet(),
                        tablet({
                            id: 8,
                            device_id: 'f0e1d2c3b4a59687',
                            name: 'Планшет пайки',
                            scanner_label: 'XB-D30 № 3',
                        }),
                    ],
                }),
            );
            renderTab();
            const user = userEvent.setup();

            expect(await screen.findByText('Сканер: XB-D30 № 3')).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Змінити сканер' })).toBeInTheDocument();
            expect(screen.getByText('Сканер не записано')).toBeInTheDocument();

            await user.click(screen.getByRole('button', { name: 'Записати сканер' }));
            const field = screen.getByRole('textbox', { name: 'Сканер планшета SM-X230' });
            await user.type(field, 'XB-D30 № 4{Enter}');
            await waitFor(() =>
                expect(devicesApi.setTabletScanner).toHaveBeenCalledWith(7, 'XB-D30 № 4'),
            );

            await user.click(screen.getByRole('button', { name: 'Змінити сканер' }));
            const filled = screen.getByRole('textbox', { name: 'Сканер планшета Планшет пайки' });
            expect(filled).toHaveValue('XB-D30 № 3');
            await user.clear(filled);
            await user.keyboard('{Enter}');
            await waitFor(() => expect(devicesApi.setTabletScanner).toHaveBeenCalledWith(8, ''));
        });

        it('the line under a tablet says what came of the last command', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({
                            command: {
                                kind: 'reboot_tablet',
                                status: 'failed',
                                sent_at: '2026-10-03T09:58:00+03:00',
                                sent_by: 'Тест Директор',
                                answered_at: '2026-10-03T09:58:20+03:00',
                                error: 'Сторінка відкрита не у Fully Kiosk - перезавантажити планшет звідси неможливо.',
                            },
                        }),
                    ],
                }),
            );
            renderTab();
            expect(
                await screen.findByText(
                    /«Перезавантажити планшет» \(Тест Директор, .*\): планшет відмовив - Сторінка відкрита не у Fully Kiosk/,
                ),
            ).toBeInTheDocument();
        });
    });

    describe('pages no PC row matched («О-4b»)', () => {
        it('the PC row points to «Сторінки без ПК у списку» instead of saying the page is gone', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    pcs: [{ ...STATION_1, page: null }],
                    pages: {
                        available: true,
                        without_pc: [
                            {
                                device_id: '0a1b2c3d4e5f6a7b',
                                code: '1_2',
                                label_uk: 'Складання 1',
                                address: '172.18.0.1',
                                seen_at: '2026-10-19T09:00:00+03:00',
                                seconds_ago: 20,
                                move_to: null,
                                move_to_label: null,
                            },
                        ],
                    },
                    tables: [{ code: '1_2', label_uk: 'Складання 1' }],
                }),
            );
            renderTab();

            expect(
                await screen.findByText(
                    'Сторінку цього ПК не впізнано за адресою - шукайте її в картці «Сторінки без ПК у списку» нижче і переносьте звідти.',
                ),
            ).toBeInTheDocument();
            expect(
                screen.queryByText(
                    'Сторінку не бачили понад 3 хв - ПК вимкнений або на іншій адресі',
                ),
            ).not.toBeInTheDocument();
            expect(screen.getByText('Сторінки без ПК у списку')).toBeInTheDocument();
        });

        it('a page without a PC row says its bond and binds by its own id («СК-28»)', async () => {
            vi.mocked(devicesApi.bindPage).mockResolvedValue({ status: 'success' });
            const unbound = {
                device_id: '0a1b2c3d4e5f6a7b',
                code: '1_2',
                label_uk: 'Складання 1',
                address: '172.18.0.1',
                seen_at: '2026-10-19T09:00:00+03:00',
                seconds_ago: 20,
                move_to: null,
                move_to_label: null,
                bound_to: null,
                bound_label: null,
                kiosk_id: 'c0ffee99aabb',
            };
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    pcs: [{ ...STATION_1, page: null }],
                    pages: {
                        available: true,
                        without_pc: [
                            unbound,
                            {
                                ...unbound,
                                device_id: '9f8e7d6c5b4a3921',
                                code: '1_3',
                                label_uk: 'Складання 2',
                                bound_to: '1_3',
                                bound_label: 'Складання 2',
                                kiosk_id: 'legacy-0123456789abcdef',
                            },
                        ],
                    },
                    tables: [
                        { code: '1_2', label_uk: 'Складання 1' },
                        { code: '1_3', label_uk: 'Складання 2' },
                    ],
                }),
            );
            const user = userEvent.setup();
            renderTab();

            expect(
                await screen.findByText('Закріплений за столом «Складання 2»'),
            ).toBeInTheDocument();
            expect(
                screen.getAllByText(
                    'Не закріплений за столом - час стенда після збою не зараховується',
                ),
            ).toHaveLength(1);
            expect(
                screen.queryByRole('button', { name: 'Закріпити за столом «Складання 2»' }),
            ).toBeNull();
            await user.click(
                screen.getByRole('button', { name: 'Закріпити за столом «Складання 1»' }),
            );
            // «СК-29»: each page names its kiosk identity, and the bind sends it back.
            expect(screen.getByText('Пристрій c0ffee')).toBeInTheDocument();
            expect(screen.getByText('Пристрій: старий кук')).toBeInTheDocument();
            await waitFor(() =>
                expect(devicesApi.bindPage).toHaveBeenCalledWith('0a1b2c3d4e5f6a7b', {
                    kiosk_id: 'c0ffee99aabb',
                    code: '1_2',
                }),
            );
        });

        it('still says the page was not seen when every page is matched', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    pcs: [{ ...STATION_1, page: null }],
                    pages: { available: true, without_pc: [] },
                    tables: [{ code: '1_2', label_uk: 'Складання 1' }],
                }),
            );
            renderTab();

            expect(
                await screen.findByText(
                    'Сторінку не бачили понад 3 хв - ПК вимкнений або на іншій адресі',
                ),
            ).toBeInTheDocument();
        });
    });

    describe('the pilot touches («Т-6a»)', () => {
        it('the tablet row and the PC row say their table touches and phone opens today', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    pcs: [
                        {
                            ...STATION_1,
                            touches_today: { available: true, touches: 0, phone_opens: 9 },
                        },
                    ],
                    tablets: [
                        tablet({ touches_today: { available: true, touches: 37, phone_opens: 2 } }),
                    ],
                }),
            );
            renderTab();
            expect(
                await screen.findByText('Дотиків за зміну: 37 · з телефона: 2'),
            ).toBeInTheDocument();
            expect(screen.getByText('Дотиків за зміну: 0 · з телефона: 9')).toBeInTheDocument();
        });

        it('says Redis is down instead of a zero', async () => {
            vi.mocked(devicesApi.getDevices).mockResolvedValue(
                page({
                    tablets: [
                        tablet({ touches_today: { available: false, touches: 0, phone_opens: 0 } }),
                    ],
                }),
            );
            renderTab();
            expect(
                await screen.findByText('Дотиків за зміну: - · з телефона: - (Redis недоступний)'),
            ).toBeInTheDocument();
        });

        it('draws fourteen days as a row per day and a column per table', async () => {
            const days = (touches: number[]) =>
                touches.map((n, i) => ({
                    day: `2026-10-${String(18 - i).padStart(2, '0')}`,
                    touches: n,
                    phone_opens: i,
                }));
            vi.mocked(devicesApi.getTouches).mockResolvedValue([
                { code: '1_1', label: 'Збирання 1', days: days([41, 12]) },
                { code: '2_1', label: 'Пайка 1', days: days([0, 3]) },
            ]);
            renderTab();

            const grid = await screen.findByRole('table', {
                name: 'У клітинці: дотики екрана / відкриття з телефона',
            });
            expect(devicesApi.getTouches).toHaveBeenCalledWith(14);
            const headers = within(grid).getAllByRole('columnheader');
            expect(headers.map((h) => h.textContent)).toEqual(['День', 'Збирання 1', 'Пайка 1']);
            const rows = within(grid).getAllByRole('row').slice(1);
            expect(rows.map((row) => row.textContent)).toEqual([
                '18.10, нд41 / 00 / 0',
                '17.10, сб12 / 13 / 1',
            ]);
        });

        it('says plainly when no device stands at a table yet', async () => {
            renderTab();
            expect(
                await screen.findByText(/Жоден планшет чи ПК ще не стоїть за столом/),
            ).toBeInTheDocument();
        });
    });
});

describe('DevicesTab — the wake service («ПГ-3a»)', () => {
    it('a silent waker is one yellow line at the top of the PCs, with what still works', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ waker: { ok: false, nets: [] } }),
        );
        renderTab();
        const line = await screen.findByText(/Служба вмикання ПК не відповідає/);
        expect(line).toHaveTextContent(
            '«Увімкнути ПК» спрацює лише через інший ПК столу на зв’язку.',
        );
        expect(line).toHaveClass('text-warning');
    });

    it('a waker that answers, or a server before it, says nothing', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(
            page({ waker: { ok: true, nets: ['192.168.0.0/24'] } }),
        );
        const { unmount } = renderTab();
        await screen.findAllByText(STATION_1.name);
        expect(screen.queryByText(/Служба вмикання ПК/)).not.toBeInTheDocument();
        unmount();

        vi.mocked(devicesApi.getDevices).mockResolvedValue(page());
        renderTab();
        await screen.findAllByText(STATION_1.name);
        expect(screen.queryByText(/Служба вмикання ПК/)).not.toBeInTheDocument();
    });
});
