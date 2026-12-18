import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import { assistantApi, type AssistantMessage } from '@/api/assistant.api';
import { devicesApi, type DevicesPage } from '@/api/devices.api';
import { directorApi, type Material } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { CONTINUE } from '@/features/assistant/SearchAnswer';

import GlobalSearch, { ASK_HINT, ASK_INVITE, ASK_ROW, type SearchTarget } from './GlobalSearch';

/**
 * One box for a panel with nine sections (C-13).
 *
 * The only search anywhere in the control panel was inside «Люди». A battery,
 * a material, a post or a printer could be found only by already knowing which
 * section holds it — which is knowledge about how the panel is built, not
 * about the plant. These tests are about a person who does not have it.
 */
vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return { ...actual, directorApi: { getBatteries: vi.fn() } };
});
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializationDictionary: vi.fn(),
            getPrinters: vi.fn(),
            // The post under a name in the results, resolved through the
            // assignable dictionary since «Е5». Not the `manage` list above it:
            // that one is a section of the palette and rides on manage_posts.
            getSpecializations: vi.fn(),
        },
    };
});
vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return { ...actual, devicesApi: { getDevices: vi.fn() } };
});
// `useSpecLabels` reads the session to decide whether it may ask for the
// dictionary at all — the palette must not spend a 403 on a viewer who only
// searches for surnames.
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
vi.mock('@/api/assistant.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/assistant.api')>();
    return { ...actual, assistantApi: { ask: vi.fn(), thread: vi.fn() } };
});

const WORKERS: StaffMember[] = [
    {
        id: 7,
        unique_code: '014',
        full_name: 'Іваненко Іван',
        specialization: 'solderer',
        system_role: 'worker',
        is_hidden: false,
        today_total: 0,
        today_output: 0,
    },
    {
        id: 8,
        unique_code: '027',
        full_name: 'Петренко Петро',
        specialization: 'welder',
        system_role: 'worker',
        is_hidden: false,
        today_total: 0,
        today_output: 0,
    },
];

const MATERIALS: Material[] = [
    // `kind` null is «вид не вказано»: every material the plant already holds
    // predates the kinds dictionary, and there is no «інше» row to sweep them into.
    { id: 3, name: 'Нікелева стрічка 0.15', current_stock: 120, unit: 'м', kind: null },
];

const ALL_RIGHTS = ['view_all_logs', 'view_warehouse', 'manage_posts', 'manage_printers'];

const DEVICE_PAGE: DevicesPage = {
    server: { printers: [], attached_unbound: [] },
    pcs: [
        {
            agent_id: 1,
            label_uk: 'Збирання 1',
            hostname: 'station-1',
            name: 'Збирання 1',
            address: '192.168.0.245',
            agent_version: '1.1',
            reports_devices: true,
            state: 'online',
            last_seen_at: '2026-09-27T10:00:00+03:00',
            registered_at: '2026-09-16T08:00:00+03:00',
            registered_by_name: 'Тест Директор',
            enrolled_at: '2026-09-16T08:30:00+03:00',
            revoked_at: null,
            revoked_by_name: null,
            uptime_seconds: 3600,
            kiosk_units: [],
            screens_open: 0,
            printers: [],
            command: null,
            devices: [
                {
                    id: 5,
                    kind: 'scanner',
                    label_uk: 'Сканер біля столу',
                    name: 'Сканер біля столу',
                    bus_path: '1-1.4',
                    vendor_id: '0c2e',
                    product_id: '0b61',
                    manufacturer: 'Honeywell',
                    product: 'Voyager',
                    serial: 'HW0042',
                    present: false,
                    first_seen_at: '2026-09-20T08:00:00+03:00',
                    last_seen_at: '2026-09-26T14:32:00+03:00',
                    absent_since: '2026-09-26T14:32:00+03:00',
                    printer: null,
                },
            ],
        },
    ],
    cards_without_pc: [],
    tablets: [],
};

/** The address the search left the panel at («Р-27» pass 3: a person opens a page). */
function WhereAmI() {
    return <span data-testid="where">{useLocation().pathname}</span>;
}

function renderSearch(
    over: {
        permissions?: string[];
        isOpen?: boolean;
        workers?: StaffMember[];
        onContinue?: (threadId: number) => void;
    } = {},
) {
    const onGo = vi.fn<(target: SearchTarget) => void>();
    const onClose = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter initialEntries={['/control-panel']}>
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
            <WhereAmI />
        </MemoryRouter>
    );
    render(
        <GlobalSearch
            isOpen={over.isOpen ?? true}
            onClose={onClose}
            workers={over.workers ?? WORKERS}
            materials={MATERIALS}
            permissions={over.permissions ?? ALL_RIGHTS}
            onGo={onGo}
            {...(over.onContinue ? { onContinue: over.onContinue } : {})}
        />,
        { wrapper },
    );
    return { onGo, onClose };
}

const type = (user: ReturnType<typeof userEvent.setup>, text: string) =>
    user.type(screen.getByLabelText('Пошук по панелі керування'), text);

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: [...ALL_RIGHTS, 'register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    vi.mocked(directorApi.getBatteries).mockResolvedValue([
        {
            id: 1,
            name: 'PRO-6S3P-EVE50E',
            norm: 40,
            norm_weld: null,
            weight: null,
            weight_gross: null,
            weight_box: null,
            weight_unit: null,
            is_active: true,
            units_per_box: null,
            // Not an article by the scheme — no form factor and no revision —
            // so the five identity columns are null, as they are on the card.
            cells_series: null,
            cells_parallel: null,
            form_factor: null,
            cell_code: null,
            revision: null,
            display_name: null,
            modification: null,
            options: null,
            geometry: null,
            cell_layout: null,
            video_url: null,
            wire_length_mm: null,
            balancer_length_mm: null,
            weld_strip: null,
            label_lines: [],
        },
    ]);
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([
        {
            id: 2,
            value: 'solderer',
            label: 'Паяльщик',
            is_retired: false,
            pay_rate_id: 1,
            pay_rate_label: 'Висока',
            pay_rate_amount: 180,
        },
    ]);
    vi.mocked(staffApi.getPrinters).mockResolvedValue({
        status: 'success',
        printers: [
            {
                code: 'people',
                label_uk: 'Принтер бейджів',
                usb_serial: 'GX-1',
                device_fallback: '/dev/usb/lp0',
                width_mm: 50,
                height_mm: 30,
                gap_mm: 2,
                darkness: 10,
                speed: 4,
                is_active: true,
                graphic_invert: false,
                print_mode: 'text' as const,
                transport: 'usb' as const,
                is_builtin: true,
                label_kinds: ['Бейдж'],
            },
        ],
        label_kinds: [],
        attached_unbound: [],
    });
});

describe('GlobalSearch', () => {
    it('finds a person and says «Люди › Список» holds them', async () => {
        const user = userEvent.setup();
        const { onGo } = renderSearch();

        await type(user, 'петр');

        const hit = screen.getByRole('button', { name: /Петренко Петро/ });
        expect(within(hit).getByText('Люди › Список')).toBeInTheDocument();

        await user.click(hit);
        // «Р-27» pass 3: a person opens their page, not the «Люди» section.
        expect(screen.getByTestId('where')).toHaveTextContent('/panel/people/8');
        expect(onGo).not.toHaveBeenCalled();
    });

    it('finds a person by payroll number — half the shop shares a surname', async () => {
        const user = userEvent.setup();
        renderSearch();

        await type(user, '014');

        expect(screen.getByRole('button', { name: /Іваненко Іван/ })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Петренко Петро/ })).not.toBeInTheDocument();
    });

    it('reaches a battery, a material, a post and a printer without knowing the section', async () => {
        const user = userEvent.setup();
        const { onGo } = renderSearch();

        await type(user, 'нікел');
        await user.click(await screen.findByRole('button', { name: /Нікелева стрічка/ }));
        expect(onGo).toHaveBeenCalledWith({ section: 'warehouse' });

        await user.clear(screen.getByLabelText('Пошук по панелі керування'));
        await type(user, 'eve50');
        await user.click(await screen.findByRole('button', { name: /PRO-6S3P-EVE50E/ }));
        expect(onGo).toHaveBeenCalledWith({ section: 'batteries' });

        // «Довідник посад» folds out of «Огляд», so that is the honest answer
        // to where a post lives — the section, not a detour through it.
        await user.clear(screen.getByLabelText('Пошук по панелі керування'));
        await type(user, 'паяльщик');
        await user.click(await screen.findByRole('button', { name: /Паяльщик/ }));
        expect(onGo).toHaveBeenCalledWith({ section: 'main' });

        await user.clear(screen.getByLabelText('Пошук по панелі керування'));
        await type(user, 'бейдж');
        await user.click(await screen.findByRole('button', { name: /Принтер бейджів/ }));
        expect(onGo).toHaveBeenCalledWith({ section: 'printers' });
    });

    it('finds a PC by its hostname and a scanner by the serial on its sticker («С-3»)', async () => {
        vi.mocked(devicesApi.getDevices).mockResolvedValue(DEVICE_PAGE);
        const user = userEvent.setup();
        const { onGo } = renderSearch({ permissions: [...ALL_RIGHTS, 'manage_devices'] });

        await type(user, 'station-1');
        await user.click(await screen.findByRole('button', { name: /Збирання 1/ }));
        expect(onGo).toHaveBeenCalledWith({ section: 'devices' });

        await user.clear(screen.getByLabelText('Пошук по панелі керування'));
        await type(user, 'hw0042');
        const hit = await screen.findByRole('button', { name: /Сканер біля столу/ });
        expect(within(hit).getByText('сканер на ПК «Збирання 1», відсутній')).toBeInTheDocument();
    });

    it('never asks for the devices without manage_devices', async () => {
        const user = userEvent.setup();
        renderSearch();

        await type(user, 'station');

        expect(devicesApi.getDevices).not.toHaveBeenCalled();
    });

    it('offers nothing from a section this viewer cannot open', async () => {
        // The server refuses these anyway; a result that answers 403 is worse
        // than no result, because it reads as the panel being broken.
        const user = userEvent.setup();
        renderSearch({ permissions: ['view_all_logs'] });

        await type(user, 'нікел');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
        expect(staffApi.getPrinters).not.toHaveBeenCalled();
    });

    it('asks the server for nothing until it is opened', () => {
        renderSearch({ isOpen: false });

        expect(directorApi.getBatteries).not.toHaveBeenCalled();
        expect(staffApi.getSpecializationDictionary).not.toHaveBeenCalled();
        expect(staffApi.getPrinters).not.toHaveBeenCalled();
        expect(staffApi.getSpecializations).not.toHaveBeenCalled();
    });

    /**
     * «Е5»: the second line under a name is the post, and the roster carries
     * the stored code. A director-typed post reached this list as `motalnyk`.
     */
    it('names a director-typed post under the name, and falls back for the rest', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'motalnyk', label: 'Мотальник' }],
        });
        renderSearch({
            workers: [
                { ...WORKERS[0]!, specialization: 'motalnyk' },
                { ...WORKERS[1]!, specialization: 'senior_welder' },
            ],
        });

        await type(user, 'енко');

        const found = await screen.findByRole('button', { name: /Іваненко Іван/ });
        await waitFor(() => expect(found).toHaveTextContent('Мотальник · таб. 014'));
        // Not in the assignable dictionary — the map compiled into the bundle
        // is still the answer for it.
        expect(screen.getByRole('button', { name: /Петренко Петро/ })).toHaveTextContent(
            'Старший зварник · таб. 027',
        );
    });

    it('does not ask for the dictionary without register_workers', async () => {
        // The palette already refuses to spend a 403 per section; the post
        // label is no different. The shipped map names what it can.
        const user = userEvent.setup();
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            permissions: ['view_all_logs'],
        });
        renderSearch({ permissions: ['view_all_logs'] });

        await type(user, 'іван');

        expect(screen.getByRole('button', { name: /Іваненко Іван/ })).toHaveTextContent(
            'Паяльщик · таб. 014',
        );
        expect(staffApi.getSpecializations).not.toHaveBeenCalled();
    });

    it('walks the list with the arrows and opens what Enter is on', async () => {
        const user = userEvent.setup();
        const { onGo } = renderSearch();

        await type(user, 'енко');
        // Post, then surname, then id — the order people are in everywhere
        // else, so «Іваненко» is first and one press down lands on «Петренко».
        await user.keyboard('{ArrowDown}{Enter}');

        expect(screen.getByTestId('where')).toHaveTextContent('/panel/people/8');
        expect(onGo).not.toHaveBeenCalled();
    });

    it('quotes the query back when it finds nothing', async () => {
        const user = userEvent.setup();
        renderSearch();

        await type(user, 'мельник');

        expect(screen.getByText(/«мельник»/)).toBeInTheDocument();
    });

    it('says what it is for before anything is typed', () => {
        renderSearch();

        expect(screen.getByText('Що шукаємо?')).toBeInTheDocument();
    });
});

/**
 * The row to the assistant («ПМ-2f» D2, «ПМ-3» A7). Surnames are what is
 * typed here, and a reflex Enter must never send one to the outside service:
 * the row asks only on a click, or on Enter after the arrows put the cursor
 * on it. It asks with «Повсякденні задачі», and the answer is drawn in the
 * window, under the hits, with its price and «Продовжити в «Асистенті»».
 */
const message = (over: Partial<AssistantMessage>): AssistantMessage => ({
    id: 1,
    role: 'assistant',
    status: 'done',
    text: null,
    reading: null,
    error_code: null,
    source: null,
    sources: null,
    web_searches: 0,
    made_with: null,
    preset: null,
    preset_name: null,
    cost_usd: null,
    seconds: null,
    created_at: '2026-12-18T10:00:00+02:00',
    ...over,
});

function answers(question: string) {
    vi.mocked(assistantApi.ask).mockResolvedValue({
        status: 'success',
        thread_id: 9,
        question: message({ id: 1, role: 'user', text: question }),
        answer: message({ id: 2, status: 'pending', preset: 'everyday' }),
    });
    vi.mocked(assistantApi.thread).mockResolvedValue({
        id: 9,
        title: question,
        updated_at: '2026-12-18T10:00:00+02:00',
        messages: [
            message({ id: 1, role: 'user', text: question }),
            message({
                id: 2,
                text: 'Зміну закриває бригадир.\nВідкрити: warehouse/stock',
                preset: 'everyday',
                preset_name: 'Повсякденні задачі',
                seconds: 4,
                cost_usd: 0.02,
            }),
        ],
    });
}

describe('GlobalSearch asks the assistant in the window («ПМ-2f», «ПМ-3» A7)', () => {
    const askRow = () => screen.queryByRole('button', { name: new RegExp(ASK_ROW) });
    const rows = () =>
        Array.from(document.querySelectorAll<HTMLButtonElement>('[data-hit]')).map(
            (row) => row.textContent,
        );

    it('offers no row and no sentence to a session that may not ask', async () => {
        const user = userEvent.setup();
        renderSearch();

        expect(screen.queryByText(new RegExp(ASK_INVITE))).not.toBeInTheDocument();
        await type(user, 'як закрити зміну');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
        expect(askRow()).not.toBeInTheDocument();
        expect(screen.queryByText(ASK_HINT)).not.toBeInTheDocument();
    });

    it('says in the opening state that a question can go to the assistant, without a long dash', () => {
        renderSearch({ onContinue: vi.fn() });

        const opening = screen.getByText(new RegExp(ASK_INVITE));
        expect(opening.textContent).toBe(
            `Введіть частину назви або прізвища: знайдемо людину, батарею, матеріал, посаду чи принтер і одразу відкриємо потрібний розділ. ${ASK_INVITE}`,
        );
        // The em dash and the en dash, by code point.
        expect(opening.textContent).not.toMatch(/[\u2014\u2013]/);
        expect(ASK_HINT).not.toMatch(/[\u2014\u2013]/);
    });

    it('draws no row for two letters, which are a piece of a surname', async () => {
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'як');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
        expect(askRow()).not.toBeInTheDocument();
    });

    it('never sends on Enter in the field, even with the row alone under «Нічого не знайдено»', async () => {
        const user = userEvent.setup();
        const { onClose, onGo } = renderSearch({ onContinue: vi.fn() });

        await type(user, '  як закрити зміну  ');

        expect(screen.getByText('Нічого не знайдено')).toBeInTheDocument();
        const row = askRow();
        expect(row).toHaveTextContent(`${ASK_ROW}: «як закрити зміну»`);
        expect(row).toHaveTextContent(ASK_HINT);
        // The cursor does not start on the row.
        expect(row).not.toHaveClass('border-accent');
        // Alone, it carries no heading of its own.
        expect(screen.queryByRole('heading', { name: 'Асистент' })).not.toBeInTheDocument();

        await user.keyboard('{Enter}');
        await user.keyboard('{Enter}');

        expect(assistantApi.ask).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
        expect(onGo).not.toHaveBeenCalled();
    });

    it('arrow down and Enter ask with the first preset and draw the answer in the window', async () => {
        answers('як закрити зміну');
        const user = userEvent.setup();
        const onContinue = vi.fn<(threadId: number) => void>();
        const { onClose } = renderSearch({ onContinue });

        await type(user, '  як закрити зміну  ');
        await user.keyboard('{ArrowDown}');
        expect(askRow()).toHaveClass('border-accent');
        await user.keyboard('{Enter}');

        expect(assistantApi.ask).toHaveBeenCalledExactlyOnceWith(
            'як закрити зміну',
            null,
            'panel',
            'everyday',
        );
        expect(await screen.findByText('Зміну закриває бригадир.')).toBeInTheDocument();
        expect(screen.getByText('Повсякденні задачі · 4 с · $0,02')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити: Склад › Залишки' })).toBeInTheDocument();
        expect(onClose).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: CONTINUE }));

        expect(onContinue).toHaveBeenCalledExactlyOnceWith(9);
        expect(onClose).toHaveBeenCalled();
    });

    it('a «Відкрити» button in the answer closes the window as it is followed', async () => {
        answers('де залишки');
        const user = userEvent.setup();
        const { onClose } = renderSearch({ onContinue: vi.fn() });

        await type(user, 'де залишки');
        await user.click(askRow()!);
        await user.click(await screen.findByRole('link', { name: 'Відкрити: Склад › Залишки' }));

        expect(onClose).toHaveBeenCalled();
    });

    it('asks on a click as well', async () => {
        answers('скільки зробили вчора');
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'скільки зробили вчора');
        await user.click(askRow()!);

        expect(assistantApi.ask).toHaveBeenCalledExactlyOnceWith(
            'скільки зробили вчора',
            null,
            'panel',
            'everyday',
        );
        expect(await screen.findByText('Зміну закриває бригадир.')).toBeInTheDocument();
    });

    it('a pointer over the row does not put the cursor on it', async () => {
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'як закрити зміну');
        await user.hover(askRow()!);
        await user.click(screen.getByLabelText('Пошук по панелі керування'));
        await user.keyboard('{Enter}');

        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('a letter typed after the arrows takes the cursor off the row', async () => {
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'як закрити зміну');
        await user.keyboard('{ArrowDown}');
        await type(user, '?');
        await user.keyboard('{Enter}');

        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('stands last under its own heading when something is found, and Enter still opens the first hit', async () => {
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'енко');

        expect(screen.getByRole('heading', { name: 'Асистент' })).toBeInTheDocument();
        const drawn = rows();
        expect(drawn).toHaveLength(3);
        expect(drawn[0]).toMatch(/Іваненко Іван/);
        expect(drawn[1]).toMatch(/Петренко Петро/);
        expect(drawn[2]).toMatch(new RegExp(`${ASK_ROW}: «енко»`));

        await user.keyboard('{Enter}');

        expect(screen.getByTestId('where')).toHaveTextContent('/panel/people/7');
        expect(assistantApi.ask).not.toHaveBeenCalled();
    });

    it('is reached by the arrows, past every hit', async () => {
        answers('енко');
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'енко');
        await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');

        expect(assistantApi.ask).toHaveBeenCalledExactlyOnceWith('енко', null, 'panel', 'everyday');
        expect(screen.getByTestId('where')).toHaveTextContent('/control-panel');
    });

    it('wraps from the first hit up to the row', async () => {
        answers('енко');
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'енко');
        await user.keyboard('{ArrowUp}{Enter}');

        expect(assistantApi.ask).toHaveBeenCalledExactlyOnceWith('енко', null, 'panel', 'everyday');
    });

    it('a refused question says the server sentence and draws no answer', async () => {
        vi.mocked(assistantApi.ask).mockRejectedValue(
            new Error('Ліміт на місяць вичерпано. Асистент запрацює з 1 числа.'),
        );
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });

        await type(user, 'як закрити зміну');
        await user.click(askRow()!);

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Ліміт на місяць вичерпано. Асистент запрацює з 1 числа.',
        );
        expect(screen.queryByRole('button', { name: CONTINUE })).not.toBeInTheDocument();
    });

    it('asks with at most the 2000 characters the field holds, and quotes 80', async () => {
        answers('як закрити зміну');
        const user = userEvent.setup();
        renderSearch({ onContinue: vi.fn() });
        const long = 'як закрити зміну '.repeat(130).slice(0, 2100);
        const field = screen.getByLabelText('Пошук по панелі керування');

        // Pasted whole: typing 2100 characters one by one says nothing more.
        fireEvent.change(field, { target: { value: long } });
        const title = askRow()!.querySelector('span span')!;
        expect(title.textContent).toBe(`${ASK_ROW}: «${long.slice(0, 79)}…»`);

        await user.click(field);
        await user.keyboard('{ArrowDown}{Enter}');

        const asked = vi.mocked(assistantApi.ask).mock.calls[0]![0];
        expect(asked).toBe(long.trim().slice(0, 2000));
        expect(asked).toHaveLength(2000);
    });
});
