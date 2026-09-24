import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import { directorApi, type Material } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import GlobalSearch, { type SearchTarget } from './GlobalSearch';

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
// `useSpecLabels` reads the session to decide whether it may ask for the
// dictionary at all — the palette must not spend a 403 on a viewer who only
// searches for surnames.
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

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

function renderSearch(
    over: { permissions?: string[]; isOpen?: boolean; workers?: StaffMember[] } = {},
) {
    const onGo = vi.fn<(target: SearchTarget) => void>();
    const onClose = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    render(
        <GlobalSearch
            isOpen={over.isOpen ?? true}
            onClose={onClose}
            workers={over.workers ?? WORKERS}
            materials={MATERIALS}
            permissions={over.permissions ?? ALL_RIGHTS}
            onGo={onGo}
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
        { id: 2, value: 'solderer', label: 'Паяльщик', is_retired: false, is_high_rate: true },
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
    it('finds a person and says «Люди» holds them', async () => {
        const user = userEvent.setup();
        const { onGo } = renderSearch();

        await type(user, 'петр');

        const hit = screen.getByRole('button', { name: /Петренко Петро/ });
        expect(within(hit).getByText('Люди')).toBeInTheDocument();

        await user.click(hit);
        expect(onGo).toHaveBeenCalledWith({ section: 'people', workerId: 8 });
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
            'Паяльник · таб. 014',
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

        expect(onGo).toHaveBeenCalledWith({ section: 'people', workerId: 8 });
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
