import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PrintersTab from './PrintersTab';
import { devicesApi } from '@/api/devices.api';
import { foremanApi } from '@/api/foreman.api';
import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import { staffApi, type PrintersPayload } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getPrinters: vi.fn(),
        createPrinter: vi.fn(),
        discoverPrinters: vi.fn(),
        updatePrinter: vi.fn(),
        deletePrinter: vi.fn(),
        assignLabelKind: vi.fn(),
        testPrint: vi.fn(),
        testPrintKind: vi.fn(),
        setLabelKindDrawn: vi.fn(),
        getKioskPassword: vi.fn(),
        changeKioskPassword: vi.fn(),
        resetKioskPassword: vi.fn(),
        newEnrollmentCode: vi.fn(),
        revokePrintAgent: vi.fn(),
        createNetworkPrinter: vi.fn(),
        getPrintersNameFit: vi.fn(),
        drawNames: vi.fn(),
        getLabelRunDefault: vi.fn(),
        setLabelRunDefault: vi.fn(),
    },
}));

// «ДР-7»: the card reads the signed-in person's rights off the session.
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));

// «Принтери столів» sits on this tab and asks for its own list: the PCs and
// their printers, since «С-3» from the devices module.
// Not the real module under the mock: it reads its schemas off staff.api,
// which this file replaces whole.
vi.mock('@/api/devices.api', () => ({
    devicesApi: { getStationPrinters: vi.fn(), addPc: vi.fn(), attach: vi.fn() },
}));

vi.mock('@/api/production.api', () => ({
    productionApi: { getWorkplaces: vi.fn() },
}));

/** Two machines that ship inside the image, and one somebody added on the screen. */
const PAYLOAD: PrintersPayload = {
    status: 'success',
    printers: [
        {
            code: 'people',
            label_uk: 'Наклейки працівників',
            usb_serial: '250207F4',
            device_fallback: 'MOCK',
            width_mm: 30,
            height_mm: 20,
            gap_mm: 2,
            darkness: 12,
            speed: 5,
            is_active: true,
            graphic_invert: false,
            print_mode: 'text' as const,
            transport: 'usb' as const,
            is_builtin: true,
            label_kinds: ['Наклейка працівника'],
            probe: { state: 'serial' as const, device: '/dev/usb/lp0' },
        },
        {
            code: 'spec',
            label_uk: 'Великі наклейки',
            usb_serial: '254607F6',
            device_fallback: 'MOCK',
            width_mm: 58,
            height_mm: 40,
            gap_mm: 3,
            darkness: 12,
            speed: 4,
            is_active: true,
            graphic_invert: false,
            print_mode: 'text' as const,
            transport: 'usb' as const,
            is_builtin: true,
            label_kinds: ['Коробка'],
            probe: { state: 'missing' as const, device: '/dev/godex_spec' },
        },
        {
            code: 'wide',
            label_uk: 'Широкий',
            usb_serial: 'AAAA1111',
            device_fallback: 'MOCK',
            width_mm: 100,
            height_mm: 60,
            gap_mm: 3,
            darkness: 12,
            speed: 4,
            is_active: false,
            graphic_invert: false,
            print_mode: 'text' as const,
            transport: 'usb' as const,
            is_builtin: false,
            label_kinds: [],
            probe: { state: 'mock' as const, device: 'MOCK' },
        },
    ],
    label_kinds: [
        {
            code: 'people',
            label_uk: 'Наклейка працівника',
            printer_code: 'people',
            drawn: false,
            layout_active: false,
        },
        {
            code: 'box',
            label_uk: 'Коробка',
            printer_code: 'spec',
            drawn: false,
            layout_active: false,
        },
    ],
    attached_unbound: [],
};

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <MemoryRouter>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </MemoryRouter>
        </QueryClientProvider>
    );
    return render(<PrintersTab />, { wrapper });
}

/** Opens one machine's card by the name printed on it. */
async function openCard(name: string) {
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: new RegExp(name) }));
    return user;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getPrinters).mockResolvedValue(PAYLOAD);
    vi.mocked(staffApi.createPrinter).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.discoverPrinters).mockResolvedValue([]);
    vi.mocked(staffApi.updatePrinter).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.deletePrinter).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.assignLabelKind).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.testPrint).mockResolvedValue({
        status: 'success',
        state: 'serial',
        device: '/dev/usb/lp0',
    });
    vi.mocked(staffApi.testPrintKind).mockResolvedValue({
        status: 'success',
        state: 'serial',
        device: '/dev/usb/lp1',
    });
    vi.mocked(staffApi.setLabelKindDrawn).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.getKioskPassword).mockResolvedValue({
        configured: true,
        updated_at: '2026-08-28T14:05:00+03:00',
    });
    vi.mocked(staffApi.changeKioskPassword).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.resetKioskPassword).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.getStationPrinters).mockResolvedValue({ pcs: [], cards_without_pc: [] });
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([]);
    vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({ names: {}, cure: {} });
    vi.mocked(staffApi.drawNames).mockResolvedValue({
        status: 'success',
        data: { drawn_kinds: ['battery_spec'] },
    });
    vi.mocked(staffApi.getLabelRunDefault).mockResolvedValue({ quantity: 10 });
    vi.mocked(foremanApi.checkSession).mockResolvedValue(sessionWith([]));
});

/** The session answer as far as the cards read it: the rights. */
function sessionWith(permissions: string[]) {
    return { permissions } as unknown as Awaited<ReturnType<typeof foremanApi.checkSession>>;
}

describe('PrintersTab', () => {
    it('shows each machine with the roll it carries and what prints on it', async () => {
        renderTab();

        const card = (await screen.findByText('Великі наклейки')).closest('button');
        expect(card).not.toBeNull();
        expect(within(card!).getByText('58×40 мм')).toBeInTheDocument();
        expect(within(card!).getByText(/254607F6/)).toBeInTheDocument();
        // Named rather than counted: this is what has to move before a deletion.
        expect(within(card!).getByText('Коробка')).toBeInTheDocument();
        expect(within(card!).getByText('Увімкнений')).toBeInTheDocument();
    });

    it('moves one kind of sticker to another machine without a deploy', async () => {
        // The owner's «выбирать принтер, на который это печатать», 19.08.2026.
        renderTab();
        const user = userEvent.setup();

        await user.selectOptions(await screen.findByLabelText('Коробка'), 'people');

        await waitFor(() => {
            expect(staffApi.assignLabelKind).toHaveBeenCalledWith('box', 'people');
        });
    });

    it('never sends the code back when a card is edited', async () => {
        // `code` is what the label kinds point at: renaming it on this screen
        // would silently reassign every sticker that prints on the machine.
        renderTab();
        const user = await openCard('Великі наклейки');

        expect(screen.queryByLabelText('Код')).not.toBeInTheDocument();
        fireEvent.change(screen.getByLabelText('Насиченість'), { target: { value: '15' } });
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updatePrinter).toHaveBeenCalled();
        });
        const [code, patch] = vi.mocked(staffApi.updatePrinter).mock.calls[0]!;
        expect(code).toBe('spec');
        expect(patch).not.toHaveProperty('code');
        expect(patch.darkness).toBe(15);
    });

    // «НЛ-1a»: the drawn sticker is one switch on the card, and a printer that
    // has never drawn one is offered a single test sticker before the save.
    it('offers one drawn test sticker before the card switches to the picture', async () => {
        renderTab();
        const user = await openCard('Великі наклейки');

        expect(screen.queryByRole('button', { name: 'Тестовий друк малюнком' })).toBeNull();
        await user.selectOptions(screen.getByLabelText('Вид наклейок'), 'picture');
        expect(screen.getByText(/поля з усіх боків однакові/)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Тестовий друк малюнком' }));
        await waitFor(() => {
            expect(staffApi.testPrint).toHaveBeenCalledWith('spec', 'picture');
        });
        expect(staffApi.updatePrinter).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => {
            expect(staffApi.updatePrinter).toHaveBeenCalled();
        });
        expect(vi.mocked(staffApi.updatePrinter).mock.calls[0]![1].print_mode).toBe('picture');
    });

    it('names only the layouts this card prints when its roll moves to one laid out ahead', async () => {
        // «П-9b»: a layout made ahead for a roll prints from the card's first
        // label — but only a kind the card prints; «Коробка» is spec's, the
        // unit label is not.
        const saved = {
            status: 'success',
            data: {
                width_mm: 60,
                height_mm: 40,
                layouts_on_roll: [
                    { kind: 'box', label_uk: 'Коробка', version: 3 },
                    { kind: 'unit_qr', label_uk: 'Етикетка виробу', version: 2 },
                ],
            },
        };
        vi.mocked(staffApi.updatePrinter).mockResolvedValue(saved);
        renderTab();
        const user = await openCard('Великі наклейки');

        fireEvent.change(screen.getByLabelText('Ширина, мм'), { target: { value: '60' } });
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(
                'Збережено. Для рулону 60 × 40 уже є збережений макет: Коробка, версія 3 — друкуватиметься він.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Етикетка виробу, версія 2/)).not.toBeInTheDocument();
    });

    it('says nothing about layouts when the save left the roll where it was', async () => {
        const saved = {
            status: 'success',
            data: {
                width_mm: 58,
                height_mm: 40,
                layouts_on_roll: [{ kind: 'box', label_uk: 'Коробка', version: 3 }],
            },
        };
        vi.mocked(staffApi.updatePrinter).mockResolvedValue(saved);
        renderTab();
        const user = await openCard('Великі наклейки');

        fireEvent.change(screen.getByLabelText('Насиченість'), { target: { value: '15' } });
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText('Збережено')).toBeInTheDocument();
        expect(screen.queryByText(/уже є збережений макет/)).not.toBeInTheDocument();
    });

    it('shows a network printer by its address and sends the address back, never a USB field', async () => {
        // «Т-3»: a Godex on Ethernet has no serial and no device on this
        // server; the address is what finds it, and the only thing edited.
        vi.mocked(staffApi.getPrinters).mockResolvedValue({
            ...PAYLOAD,
            printers: [
                ...PAYLOAD.printers,
                {
                    code: 'st_3',
                    label_uk: 'Принтер столу «Збирання 2»',
                    usb_serial: '',
                    device_fallback: '',
                    width_mm: 30,
                    height_mm: 20,
                    gap_mm: 2,
                    darkness: 12,
                    speed: 4,
                    is_active: true,
                    graphic_invert: false,
                    print_mode: 'text' as const,
                    transport: 'tcp' as const,
                    address: '192.168.0.60',
                    is_builtin: false,
                    label_kinds: [],
                    probe: { state: 'network' as const, device: '192.168.0.60:9100' },
                },
            ],
        });
        renderTab();

        const card = (await screen.findByText('Принтер столу «Збирання 2»')).closest('button');
        expect(card).not.toBeNull();
        expect(within(card!).getByText('Адреса 192.168.0.60, порт 9100')).toBeInTheDocument();
        expect(within(card!).getByText('мережа')).toBeInTheDocument();

        const user = await openCard('Принтер столу «Збирання 2»');
        const field = screen.getByLabelText('Адреса в мережі');
        await user.clear(field);
        await user.type(field, '192.168.0.61');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updatePrinter).toHaveBeenCalled();
        });
        const [code, patch] = vi.mocked(staffApi.updatePrinter).mock.calls[0]!;
        expect(code).toBe('st_3');
        expect(patch).toMatchObject({ address: '192.168.0.61' });
        expect(patch).not.toHaveProperty('usb_serial');
        expect(patch).not.toHaveProperty('device_fallback');
    });

    it('will not offer to delete a machine that also ships inside the image', async () => {
        // Deleting the row would not remove the printer, only make it
        // uneditable: the print worker falls back to the built-in card.
        renderTab();
        await openCard('Наклейки працівників');

        expect(screen.queryByRole('button', { name: 'Видалити' })).not.toBeInTheDocument();
        expect(screen.getByText(/Вбудований принтер/)).toBeInTheDocument();
    });

    it('asks before deleting a machine somebody added', async () => {
        renderTab();
        const user = await openCard('Широкий');

        await user.click(screen.getByRole('button', { name: 'Видалити' }));
        const dialog = await screen.findByRole('dialog', { name: /Видалити принтер/ });
        expect(staffApi.deletePrinter).not.toHaveBeenCalled();
        await user.click(within(dialog).getByRole('button', { name: 'Видалити' }));

        await waitFor(() => {
            expect(staffApi.deletePrinter).toHaveBeenCalledWith('wide');
        });
    });

    it('holds geometry inside what a roll can be', async () => {
        // ^W900 does not fail on a 58 mm roll — it prints one label across ten.
        renderTab();
        const user = await openCard('Широкий');

        const width = screen.getByLabelText('Ширина, мм');
        fireEvent.change(width, { target: { value: '900' } });
        expect(width).toHaveValue('200');

        await user.click(screen.getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => {
            expect(staffApi.updatePrinter).toHaveBeenCalled();
        });
        expect(vi.mocked(staffApi.updatePrinter).mock.calls[0]![1].width_mm).toBe(200);
    });

    it('adds a machine with the code that was typed', async () => {
        // «Размеры наклеек должны быть добавляемыми» — a new card, not a deploy.
        renderTab();
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: /Новий принтер/ }));

        await user.type(screen.getByLabelText('Код'), 'BOX2');
        await user.type(screen.getByLabelText('Назва'), 'Коробкові наклейки');
        await user.type(screen.getByLabelText('Серійний номер USB'), '254607F7');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.createPrinter).toHaveBeenCalled();
        });
        expect(vi.mocked(staffApi.createPrinter).mock.calls[0]![0]).toMatchObject({
            // Lower-cased as it is typed: the code is a key, not a caption.
            code: 'box2',
            label_uk: 'Коробкові наклейки',
            usb_serial: '254607F7',
            device_fallback: 'MOCK',
            is_active: true,
        });
    });
    it('says on the card where each machine would actually print', async () => {
        // 20.08.2026: nothing came out of any of the three printers and no
        // screen could say why. A card holding MOCK emulates and reports
        // success; a card naming a device with no udev rule dies in a worker.
        renderTab();

        const healthy = (await screen.findByText('Наклейки працівників')).closest('button');
        expect(
            within(healthy!).getByText(/Знайдено за серійним номером: .dev.usb.lp0/),
        ).toBeInTheDocument();

        const broken = (await screen.findByText('Великі наклейки')).closest('button');
        expect(within(broken!).getByText(/не створено правило udev/)).toBeInTheDocument();

        const emulated = (await screen.findByText('Широкий')).closest('button');
        expect(within(emulated!).getByText(/Емуляція/)).toBeInTheDocument();
    });

    it('prints one test label at the machine whose card is open', async () => {
        renderTab();
        const user = await openCard('Наклейки працівників');

        await user.click(screen.getByRole('button', { name: 'Тестовий друк' }));

        await waitFor(() => {
            expect(staffApi.testPrint).toHaveBeenCalledWith('people', undefined);
        });
    });

    // «З-0»: the printer day asks the machine for the unit QR in one mode, and
    // the panel now sends the mode instead of somebody typing a curl.
    it('prints the unit QR in the mode the person picked, and says which test went out', async () => {
        vi.mocked(staffApi.testPrint).mockResolvedValue({
            status: 'success',
            state: 'serial',
            device: '/dev/usb/lp0',
        });
        renderTab();
        const user = await openCard('Наклейки працівників');

        await user.selectOptions(screen.getByLabelText('Що надрукує тест'), 'native');
        expect(screen.getByText(/режими 1, 3 і 5/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Тестовий друк' }));

        await waitFor(() => {
            expect(staffApi.testPrint).toHaveBeenCalledWith('people', 'native');
        });
        expect(
            await screen.findByText('Тест QR текстом (3 етикетки) відправлено на /dev/usb/lp0'),
        ).toBeInTheDocument();
    });

    it('says the label did not print when the machine is only emulating', async () => {
        vi.mocked(staffApi.testPrint).mockResolvedValue({
            status: 'success',
            state: 'mock',
            device: 'MOCK',
        });
        renderTab();
        const user = await openCard('Наклейки працівників');

        await user.click(screen.getByRole('button', { name: 'Тестовий друк' }));

        expect(await screen.findByText(/наклейка не друкувалася/)).toBeInTheDocument();
    });
});

describe('discovering a new printer', () => {
    /** Opens the creation form and returns the user driving it. */
    async function openCreation() {
        renderTab();
        const user = userEvent.setup();
        await user.click(await screen.findByRole('button', { name: /Новий принтер/ }));
        return user;
    }

    it('fills the serial field from the one unknown machine on the bus', async () => {
        // Batch «Г6»: the serial reaches the card without anybody opening a
        // shell on the server.
        vi.mocked(staffApi.discoverPrinters).mockResolvedValue([
            { serial: 'NEWCOMER01', dev_path: '/dev/usb/lp3' },
        ]);
        const user = await openCreation();

        await user.click(screen.getByRole('button', { name: 'Знайти новий принтер' }));

        await waitFor(() => {
            expect(screen.getByLabelText('Серійний номер USB')).toHaveValue('NEWCOMER01');
        });
    });

    it('says so when nothing new is attached', async () => {
        vi.mocked(staffApi.discoverPrinters).mockResolvedValue([]);
        const user = await openCreation();

        await user.click(screen.getByRole('button', { name: 'Знайти новий принтер' }));

        expect(await screen.findByText(/Нічого нового не підключено/)).toBeInTheDocument();
        expect(screen.getByLabelText('Серійний номер USB')).toHaveValue('');
    });

    it('lets the person choose when several unknown machines are attached', async () => {
        vi.mocked(staffApi.discoverPrinters).mockResolvedValue([
            { serial: 'NEWCOMER01', dev_path: '/dev/usb/lp3' },
            { serial: 'NEWCOMER02', dev_path: '/dev/usb/lp4' },
        ]);
        const user = await openCreation();

        await user.click(screen.getByRole('button', { name: 'Знайти новий принтер' }));

        await user.click(await screen.findByRole('button', { name: 'NEWCOMER02' }));
        expect(screen.getByLabelText('Серійний номер USB')).toHaveValue('NEWCOMER02');
        expect(screen.queryByRole('button', { name: 'NEWCOMER01' })).not.toBeInTheDocument();
    });

    it('does not offer the scan on an existing card', async () => {
        // The scan answers only with machines no card describes, so on a card
        // being edited it could never name the machine in question.
        renderTab();
        await openCard('Великі наклейки');

        expect(
            screen.queryByRole('button', { name: 'Знайти новий принтер' }),
        ).not.toBeInTheDocument();
    });
});

/**
 * Batch «Д5». The office plugged in a GODEX and waited for it to appear on
 * this screen; nothing did, because the only thing that knew about it was a
 * button on a form nobody had a reason to open. It now arrives on its own,
 * saying what it is and what it cannot do.
 */
describe('a machine that is plugged in and on no card', () => {
    const GHOST = { serial: 'NEWCOMER01', dev_path: '/dev/usb/lp3' };

    beforeEach(() => {
        vi.mocked(staffApi.getPrinters).mockResolvedValue({
            ...PAYLOAD,
            attached_unbound: [GHOST],
        });
    });

    it('appears by itself and says nothing will print on it', async () => {
        renderTab();

        expect(await screen.findByText('Принтер без картки')).toBeInTheDocument();
        expect(screen.getByText(/NEWCOMER01/)).toBeInTheDocument();
        expect(screen.getByText('Підключений, без картки')).toBeInTheDocument();
        expect(screen.getByText(/друкувати на нього нічого не піде/)).toBeInTheDocument();
    });

    it('is not counted among the machines that can print', async () => {
        renderTab();

        await screen.findByText('Принтер без картки');
        const heading = screen.getByRole('heading', { name: /Принтери та формати/ });
        // Four devices on the bus, three of them able to print anything.
        expect(within(heading).getByText('3')).toBeInTheDocument();
    });

    it('opens a new card with the serial already in the field', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Створити картку' }));

        expect(await screen.findByRole('dialog')).toBeInTheDocument();
        expect(screen.getByLabelText('Серійний номер USB')).toHaveValue('NEWCOMER01');
        // The rest of the form is still empty: the serial is the one thing the
        // kernel knows, and a guessed roll size prints on the wrong paper.
        expect(screen.getByLabelText('Код')).toHaveValue('');
    });
});

describe('the tablets password', () => {
    it('lives in «Система» since «И-1», and this tab never asks for it', async () => {
        renderTab();

        expect(await screen.findByText('Наклейки працівників')).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Пароль планшетів' })).not.toBeInTheDocument();
        expect(staffApi.getKioskPassword).not.toHaveBeenCalled();
    });
});

/**
 * A machine on a table's own PC («М-6»).
 *
 * Every other row on this tab is described by a device node this server can
 * look at. These are described by a PC that calls in, so a row that only said
 * «не знайдено» would send somebody to the server room to look for a cable
 * that is two hundred metres away. The three silences are three different
 * errands — nobody has enrolled it, the PC is off, the PC is up and the
 * printer is not — and the badge says which end of the cable the machine hangs
 * off at all.
 */
describe('a printer that hangs off a station PC', () => {
    const station = (over: Partial<PrintersPayload['printers'][number]>) => ({
        code: 'st_1_2',
        label_uk: 'Принтер столу «Складання 1»',
        usb_serial: '',
        device_fallback: 'MOCK',
        width_mm: 58,
        height_mm: 40,
        gap_mm: 3,
        darkness: 12,
        speed: 4,
        is_active: true,
        graphic_invert: false,
        print_mode: 'text' as const,
        transport: 'agent' as const,
        is_builtin: false,
        label_kinds: ['Етикетка виробу'],
        probe: { state: 'agent_pending' as const, device: '' },
        ...over,
    });

    function withStations(...printers: PrintersPayload['printers']) {
        vi.mocked(staffApi.getPrinters).mockResolvedValue({ ...PAYLOAD, printers });
    }

    it('turns each of the three silences into the errand that ends it', async () => {
        withStations(
            station({}),
            station({
                code: 'st_1_3',
                label_uk: 'Принтер столу «Складання 2»',
                probe: { state: 'agent_offline', device: '' },
            }),
            station({
                code: 'st_1_4',
                label_uk: 'Принтер столу «Складання 3»',
                probe: { state: 'agent_no_device', device: '/dev/godex_assembly' },
            }),
        );
        renderTab();

        expect(
            await screen.findByText('Очікує реєстрації: агент на ПК столу ще не ввів код'),
        ).toBeInTheDocument();
        expect(
            screen.getByText('ПК столу не на зв’язку — перевірте живлення і мережу ПК'),
        ).toBeInTheDocument();
        expect(
            screen.getByText('ПК столу на зв’язку, але не бачить принтер (/dev/godex_assembly)'),
        ).toBeInTheDocument();
    });

    it('says the device is the station PC business, not a serial this server would know', async () => {
        withStations(station({}));
        renderTab();

        expect(await screen.findByText('Пристрій обирає ПК столу')).toBeInTheDocument();
        // The serial column of a server printer would name a machine this
        // server has never seen.
        expect(screen.queryByText(/Серійний/)).toBeNull();
    });

    it('names which end of the cable every machine hangs off', async () => {
        withStations(...PAYLOAD.printers, station({}));
        renderTab();

        expect(await screen.findByText('агент столу')).toBeInTheDocument();
        expect(screen.getAllByText('USB сервера')).toHaveLength(PAYLOAD.printers.length);
    });
});

describe('«Назви, що не влазять» («НЛ-3b»)', () => {
    it('counts the cards per printer and links each to its card', async () => {
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: {
                spec: [
                    { id: 41, name: 'PRO-3S4P-21700-EVE50PL-01' },
                    { id: 42, name: 'PRO-4S4P-21700-EVE50PL-01' },
                ],
            },
            cure: {},
        });
        renderTab();

        const line = await screen.findByText('Назви, що не влазять: 2');
        const user = userEvent.setup();
        await user.click(line);
        const link = screen.getByRole('link', { name: 'PRO-3S4P-21700-EVE50PL-01' });
        expect(link).toHaveAttribute('href', '/panel/catalog/batteries?card=41');
    });

    it('draws no line for a printer where every name fits', async () => {
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: { spec: [] },
            cure: {},
        });
        renderTab();

        await screen.findByText('Великі наклейки');
        await waitFor(() => expect(staffApi.getPrintersNameFit).toHaveBeenCalled());
        expect(screen.queryByText(/Назви, що не влазять/)).toBeNull();
    });
});

describe('«Друкувати малюнком» («НЛ-4», P-182 F2)', () => {
    const LONG = { id: 41, name: 'PRO-3S4P-21700-EVE50PL-01' };
    const DRAW_LINE = 'Назви, що не влазять: 1 — цей формат друкується шрифтом принтера.';
    const PRESS = 'Друкувати малюнком';

    it('names the font as the cause and switches the printer in one request', async () => {
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: { spec: [LONG] },
            cure: { spec: 'draw' },
        });
        renderTab();
        const user = userEvent.setup();

        expect(await screen.findByText(DRAW_LINE)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: PRESS }));

        await waitFor(() => expect(staffApi.drawNames).toHaveBeenCalledWith('spec'));
        expect(staffApi.drawNames).toHaveBeenCalledTimes(1);
        expect(
            await screen.findByText('«Великі наклейки» тепер друкує назви малюнком'),
        ).toBeInTheDocument();
        await waitFor(() => expect(staffApi.getPrintersNameFit).toHaveBeenCalledTimes(2));
    });

    it('says the server reason under the press when it is refused', async () => {
        const reason = 'Діє збережений макет — він друкується шрифтом принтера.';
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: { spec: [LONG] },
            cure: { spec: 'draw' },
        });
        vi.mocked(staffApi.drawNames).mockRejectedValue(new ApiError(422, { detail: reason }));
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: PRESS }));

        expect(await screen.findByRole('alert')).toHaveTextContent(reason);
        expect(screen.queryByText(/тепер друкує назви малюнком/)).toBeNull();
    });

    it('says a saved layout holds the font and offers nothing', async () => {
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: { spec: [LONG] },
            cure: { spec: 'layout' },
        });
        renderTab();

        expect(
            await screen.findByText(
                'Назви, що не влазять: 1 — діє збережений макет, він друкується шрифтом принтера.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: PRESS })).toBeNull();
    });

    it('keeps the bare count where the names overflow even drawn', async () => {
        vi.mocked(staffApi.getPrintersNameFit).mockResolvedValue({
            names: { spec: [LONG] },
            cure: {},
        });
        renderTab();

        expect(await screen.findByText('Назви, що не влазять: 1')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: PRESS })).toBeNull();
    });
});

describe('«Скільки етикеток пропонувати спочатку» («ДР-7»)', () => {
    const FIELD = 'Скільки етикеток пропонувати спочатку';

    it('lets manage_system change the number and keeps what the server answered', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(sessionWith(['manage_system']));
        vi.mocked(staffApi.setLabelRunDefault).mockResolvedValue({ quantity: 50 });
        renderTab();

        const field = await screen.findByLabelText(FIELD);
        expect(field).toHaveValue('10');
        expect(
            screen.getByText(/Стільки стоїть у полі «Кількість етикеток», коли відкривають друк/),
        ).toBeInTheDocument();
        fireEvent.change(field, { target: { value: '50' } });
        await userEvent.setup().click(screen.getByRole('button', { name: 'Зберегти кількість' }));

        await waitFor(() => expect(staffApi.setLabelRunDefault).toHaveBeenCalledWith(50));
        expect(await screen.findByLabelText(FIELD)).toHaveValue('50');
    });

    it('says why a refused number was refused and keeps the stored one', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(sessionWith(['manage_system']));
        vi.mocked(staffApi.setLabelRunDefault).mockRejectedValue(
            new ApiError(400, { detail: 'Кількість етикеток спочатку — від 1 до 200.' }),
        );
        renderTab();

        const field = await screen.findByLabelText(FIELD);
        fireEvent.change(field, { target: { value: '500' } });
        await userEvent.setup().click(screen.getByRole('button', { name: 'Зберегти кількість' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Кількість етикеток спочатку — від 1 до 200.',
        );
        // The typed number stays to correct; the server's stays 10.
        expect(screen.getByLabelText(FIELD)).toHaveValue('500');
        expect(staffApi.getLabelRunDefault).toHaveBeenCalledTimes(1);
    });

    it('shows the number as text to somebody without manage_system', async () => {
        renderTab();

        expect(
            await screen.findByText(/Змінити може той, хто має право «Керує системою»/),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText(FIELD)).toBeNull();
        expect(screen.queryByRole('button', { name: 'Зберегти кількість' })).toBeNull();
    });
});

describe('«Малюнком» per kind of sticker («НЛ-1b»)', () => {
    const NEEDS_PICTURE = 'Спершу перемкніть принтер на «Малюнок (рівні поля)».';
    const LAYOUT_WINS = 'Діє збережений макет — він друкується шрифтом принтера.';

    /** The payload with the spec printer in the given mode and the box kind as given. */
    function withBox(
        box: Partial<PrintersPayload['label_kinds'][number]>,
        mode: 'text' | 'picture' = 'picture',
    ) {
        vi.mocked(staffApi.getPrinters).mockResolvedValue({
            ...PAYLOAD,
            printers: PAYLOAD.printers.map((p) =>
                p.code === 'spec' ? { ...p, print_mode: mode } : p,
            ),
            label_kinds: PAYLOAD.label_kinds.map((k) => (k.code === 'box' ? { ...k, ...box } : k)),
        });
    }

    /** The box kind's own row: its select, its switch and its test button. */
    async function boxRow() {
        const select = await screen.findByLabelText('Коробка');
        return within(select.closest<HTMLElement>('[data-kind]')!);
    }

    it('is inactive with its reason while the printer prints by its own font', async () => {
        renderTab();
        const row = await boxRow();

        expect(row.getByRole('switch', { name: /Малюнком/ })).toBeDisabled();
        expect(row.getByText(NEEDS_PICTURE)).toBeInTheDocument();
    });

    it('is inactive with its reason while a saved layout is active', async () => {
        withBox({ layout_active: true });
        renderTab();
        const row = await boxRow();

        expect(row.getByRole('switch', { name: /Малюнком/ })).toBeDisabled();
        expect(row.getByText(LAYOUT_WINS)).toBeInTheDocument();
    });

    it('turns one kind on and says which kind now prints drawn', async () => {
        withBox({});
        renderTab();
        const user = userEvent.setup();
        const row = await boxRow();

        await user.click(row.getByRole('switch', { name: /Малюнком/ }));

        await waitFor(() => {
            expect(staffApi.setLabelKindDrawn).toHaveBeenCalledWith('box', true);
        });
        expect(await screen.findByText('«Коробка» тепер друкується малюнком')).toBeInTheDocument();
    });

    it('can always be turned off, even after the printer went back to its font', async () => {
        withBox({ drawn: true }, 'text');
        renderTab();
        const user = userEvent.setup();
        const row = await boxRow();

        const toggle = row.getByRole('switch', { name: /Малюнком/ });
        expect(toggle).toBeEnabled();
        await user.click(toggle);

        await waitFor(() => {
            expect(staffApi.setLabelKindDrawn).toHaveBeenCalledWith('box', false);
        });
    });

    it('says the server reason when the switch is refused', async () => {
        withBox({});
        vi.mocked(staffApi.setLabelKindDrawn).mockRejectedValue(
            new ApiError(422, { detail: LAYOUT_WINS }),
        );
        renderTab();
        const user = userEvent.setup();
        const row = await boxRow();

        await user.click(row.getByRole('switch', { name: /Малюнком/ }));

        await waitFor(() => {
            expect(screen.getAllByText(LAYOUT_WINS).length).toBeGreaterThan(0);
        });
    });

    it('prints that kind drawn on its own printer, whatever the switch says', async () => {
        renderTab();
        const user = userEvent.setup();
        const row = await boxRow();

        await user.click(row.getByRole('button', { name: 'Надрукувати пробну малюнком' }));

        await waitFor(() => {
            expect(staffApi.testPrintKind).toHaveBeenCalledWith('spec', 'box');
        });
        expect(
            await screen.findByText(
                'Пробну наклейку «Коробка» малюнком відправлено на /dev/usb/lp1',
            ),
        ).toBeInTheDocument();
    });
});
