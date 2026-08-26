import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import SpecializationsPanel from './SpecializationsPanel';
import { staffApi, type SystemRolesPayload } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getSpecializationDictionary: vi.fn(),
        createSpecialization: vi.fn(),
        setSpecializationRetired: vi.fn(),
        setSpecializationHighRate: vi.fn(),
        setSpecializationDefaultRole: vi.fn(),
        reorderSpecializations: vi.fn(),
        getSystemRoles: vi.fn(),
        createSystemRole: vi.fn(),
        updateSystemRole: vi.fn(),
        deleteSystemRole: vi.fn(),
    },
}));

function renderPanel(props: { canEditBundles?: boolean } = {}) {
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
    return render(<SpecializationsPanel {...props} />, { wrapper });
}

type Bundle = SystemRolesPayload['data'][number];

/** One «набір прав» as GET /admin/roles ships it, boring fields filled in. */
function bundle(over: Partial<Bundle> = {}): Bundle {
    return {
        role: 'worker',
        label: 'Працівник',
        rank: 0,
        display_order: 70,
        is_builtin: true,
        is_management: false,
        long_session: false,
        is_protected: false,
        locked_permissions: [],
        holders: 0,
        posts: 0,
        permissions: [{ code: 'print_labels', label: 'Друкує етикетки' }],
        ...over,
    };
}

/** The whole GET /admin/roles answer, with the bundles swappable per test. */
function rolesPayload(data: Bundle[]): SystemRolesPayload {
    return {
        status: 'success',
        data,
        all_permissions: [
            { code: 'print_labels', label: 'Друкує етикетки' },
            { code: 'manage_system', label: 'Керує системою' },
            { code: 'delete_workers', label: 'Видаляє працівників' },
        ],
        viewer_rank: 6,
        // Deliberately short of `delete_workers`: a right the viewer does not
        // hold is a right they may not hand out, and the matrix says so.
        viewer_permissions: ['print_labels', 'manage_system'],
        full_authority_rank: 6,
    };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([
        {
            id: 1,
            value: 'solderer',
            label: 'Паяльщик',
            is_retired: false,
            is_high_rate: true,
            display_order: 1,
            holders: 7,
            default_role_code: 'worker',
            default_role_label: 'Працівник',
        },
        {
            id: 2,
            value: 'мотальник',
            label: 'мотальник',
            is_retired: true,
            is_high_rate: false,
            display_order: 2,
            holders: 0,
            default_role_code: 'worker',
            default_role_label: 'Працівник',
        },
    ]);
    // Deliberately handed over out of order, and with the two top roles sharing
    // a rank: sorting by rank alone would leave that pair to the array's own
    // order, which is the defect display_order was added to settle.
    vi.mocked(staffApi.getSystemRoles).mockResolvedValue(
        rolesPayload([
            bundle(),
            bundle({
                role: 'super_admin',
                label: 'Керівник',
                rank: 6,
                display_order: 20,
                is_management: true,
                long_session: true,
                is_protected: true,
                locked_permissions: ['manage_system'],
                permissions: [{ code: 'manage_system', label: 'Керує системою' }],
            }),
            bundle({
                role: 'super_admin',
                label: 'Директор',
                rank: 6,
                display_order: 10,
                is_management: true,
                long_session: true,
                permissions: [{ code: 'manage_system', label: 'Керує системою' }],
            }),
            bundle({
                role: 'testers',
                label: 'Контролери якості',
                rank: 2,
                display_order: 80,
                is_builtin: false,
                permissions: [{ code: 'print_labels', label: 'Друкує етикетки' }],
            }),
        ]),
    );
});

describe('SpecializationsPanel', () => {
    it('shows every dictionary row with its state', async () => {
        renderPanel();

        expect(await screen.findByText('Паяльщик')).toBeInTheDocument();
        expect(screen.getByText('мотальник')).toBeInTheDocument();
        // The retired row offers restore, the active one offers retire.
        expect(screen.getByRole('button', { name: 'Повернути' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вивести' })).toBeInTheDocument();
    });

    it('retires a post through the API', async () => {
        vi.mocked(staffApi.setSpecializationRetired).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Вивести' }));

        await waitFor(() => {
            expect(staffApi.setSpecializationRetired).toHaveBeenCalledWith(1, true);
        });
    });

    it('flips the pay tier through the API', async () => {
        vi.mocked(staffApi.setSpecializationHighRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        await screen.findByText('Паяльщик');
        // Two rows, two switches, roster order: solderer (high) first.
        const switches = screen.getAllByRole('switch');
        expect(switches[0]).toBeChecked();
        expect(switches[1]).not.toBeChecked();

        await userEvent.click(switches[1]!);

        await waitFor(() => {
            expect(staffApi.setSpecializationHighRate).toHaveBeenCalledWith(2, true);
        });
    });

    it('creates a post from the trimmed input, carrying the chosen bundle', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.type(
            await screen.findByLabelText('Назва нової посади'),
            '  Фрезерувальник  ',
        );
        await userEvent.click(screen.getByRole('button', { name: /Додати$/ }));

        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', 'worker');
        });
    });

    it('never offers a password-login bundle to a post', async () => {
        renderPanel();

        // The matrix below renders from the same query — waiting for it is
        // waiting for the bundles to have arrived at all.
        await screen.findByRole('button', { name: /Контролери якості/ });
        const picker = screen.getByLabelText('Набір прав для нової посади');
        const options = [...picker.querySelectorAll('option')].map((o) => o.textContent);
        // A person registered onto a post has no password and no Telegram, so
        // a long-session bundle would create an account nobody can log into.
        expect(options).not.toContain('Директор');
        expect(options).not.toContain('Керівник');
        expect(options).toContain('Працівник');
        expect(options).toContain('Контролери якості');
    });

    it('refuses a blank name without calling the API', async () => {
        renderPanel();

        await screen.findByText('Паяльщик');
        await userEvent.click(screen.getByRole('button', { name: /Додати$/ }));

        expect(staffApi.createSpecialization).not.toHaveBeenCalled();
        expect(screen.getByText('Вкажіть назву посади')).toBeInTheDocument();
    });

    it('offers a drag handle per row — the order drives every report sort', async () => {
        renderPanel();

        expect(
            await screen.findByRole('button', { name: 'Перетягнути: Паяльщик' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Перетягнути: мотальник' })).toBeInTheDocument();
    });

    it('opens the info modal with the holders count and the post’s bundle', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));

        expect(screen.getByText('Осіб на посаді')).toBeInTheDocument();
        expect(screen.getByText('7')).toBeInTheDocument();
        expect(screen.getByText('Висока')).toBeInTheDocument();
        expect(screen.getByLabelText('Набір прав')).toHaveValue('worker');
    });

    it('repoints a post at another bundle without touching the people on it', async () => {
        vi.mocked(staffApi.setSpecializationDefaultRole).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));
        await userEvent.selectOptions(screen.getByLabelText('Набір прав'), 'testers');

        await waitFor(() => {
            expect(staffApi.setSpecializationDefaultRole).toHaveBeenCalledWith(1, 'testers');
        });
    });
});

/**
 * The control panel must list every system role and let the director choose
 * the rights each one carries — the owner's ask, batch 10.
 *
 * The block was a read-only viewer: a role was a dictionary in the backend
 * code, so a new one meant a deploy. The rights are rows now, and this is the
 * one screen that edits them — including the click that would lock the plant
 * out of its own system, which is why the guards are mirrored here.
 */
describe('SpecializationsPanel rights matrix', () => {
    it('lists the bundles in the server order, not by rank', async () => {
        renderPanel();

        // «Директор» heads the list, «Керівник» follows, then «Працівник» —
        // the owner's complaint in batch 10 was seeing the first two swapped.
        const director = await screen.findByRole('button', { name: /Директор/ });
        const keril = screen.getByRole('button', { name: /Керівник/ });
        const worker = screen.getByRole('button', { name: /Працівник/ });
        expect(director.compareDocumentPosition(keril)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        expect(keril.compareDocumentPosition(worker)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });

    it('opens «Керівник» for editing but bolts down the rights it repairs with', async () => {
        // It used to open read-only in full. The owner, 21.08.2026, wanted the
        // checkboxes; what stays fixed is the pair without which the recovery
        // account cannot reach the screen that would put the rest back.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Керівник/ }));

        expect(screen.getByText(/аварійний доступ до системи/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Керує системою/ })).toBeDisabled();
        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeEnabled();
    });

    it('lets a director edit a bundle standing on their own step', async () => {
        // «Директор» is rank 6 and so is the director reading it. The guard
        // demanded strictly below, which is one step stricter than the ladder
        // the same system applies to people — and that is the whole complaint.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Директор/ }));

        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Керує системою/ })).toBeEnabled();
    });

    it('greys out a right the viewer does not hold themselves', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Контролери якості/ }));

        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeEnabled();
        expect(screen.getByRole('switch', { name: /Видаляє працівників/ })).toBeDisabled();
    });

    it('saves the whole rights row, because the matrix has no partial state', async () => {
        vi.mocked(staffApi.updateSystemRole).mockResolvedValue({
            status: 'success',
            data: { code: 'testers', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Контролери якості/ }));
        await userEvent.click(screen.getByRole('switch', { name: /Керує системою/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updateSystemRole).toHaveBeenCalledWith('testers', {
                label: 'Контролери якості',
                rank: 2,
                permissions: ['print_labels', 'manage_system'],
                is_management: false,
                long_session: false,
            });
        });
    });

    it('creates a bundle and fills its latin code in from the Ukrainian name', async () => {
        vi.mocked(staffApi.createSystemRole).mockResolvedValue({
            status: 'success',
            data: { code: 'komirnyk', label: 'Комірник' },
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Додати набір прав/ }));
        await userEvent.type(screen.getByLabelText('Назва'), 'Комірник');
        await userEvent.click(screen.getByRole('switch', { name: /Друкує етикетки/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Створити' }));

        await waitFor(() => {
            expect(staffApi.createSystemRole).toHaveBeenCalledWith({
                code: 'komirnyk',
                label: 'Комірник',
                rank: 0,
                permissions: ['print_labels'],
                is_management: false,
                long_session: false,
            });
        });
    });

    it('refuses to delete a bundle somebody wears — the people move first', async () => {
        vi.mocked(staffApi.getSystemRoles).mockResolvedValue(
            rolesPayload([
                bundle({
                    role: 'testers',
                    label: 'Контролери якості',
                    rank: 2,
                    is_builtin: false,
                    holders: 3,
                }),
            ]),
        );
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Контролери якості/ }));

        expect(
            screen.getByRole('button', { name: /Видалити \(спочатку звільніть\)/ }),
        ).toBeDisabled();
    });
});

/**
 * The same panel in the HR manager's hands, since 21.08.2026: the dictionary
 * moved from MANAGE_SYSTEM to MANAGE_POSTS because handing over the audit log
 * and the printer registry so somebody may type «Фрезерувальник» is not a
 * trade anybody would make. The rights matrix did NOT move with it.
 */
describe('SpecializationsPanel without the rights matrix', () => {
    it('never asks the server for the matrix it may not show', async () => {
        renderPanel({ canEditBundles: false });

        // The dictionary still loads; /admin/roles is every permission in the
        // system, and a payload fetched and then hidden is a payload in
        // somebody's browser.
        expect(await screen.findByText('Паяльщик')).toBeInTheDocument();
        expect(staffApi.getSystemRoles).not.toHaveBeenCalled();
    });

    it('drops the bundles section rather than hiding it', async () => {
        renderPanel({ canEditBundles: false });

        await screen.findByText('Паяльщик');
        expect(screen.queryByText('Системні ролі (набори прав)')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Додати набір прав' })).not.toBeInTheDocument();
        // With the query disabled the list would be empty, and an empty list
        // announcing that the rights map failed to load is worse than no list.
        expect(screen.queryByText('Набори прав не завантажилися')).not.toBeInTheDocument();
    });

    it('creates a post without offering a bundle to point it at', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({ status: 'success' });
        renderPanel({ canEditBundles: false });

        await screen.findByText('Паяльщик');
        expect(screen.queryByLabelText('Набір прав для нової посади')).not.toBeInTheDocument();

        await userEvent.type(screen.getByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));

        // «Працівник» — the least privileged bundle, and what every post
        // granted before posts carried rights at all. A director re-points it.
        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', 'worker');
        });
    });

    it('shows which bundle a post grants, without letting it be changed', async () => {
        renderPanel({ canEditBundles: false });

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));

        // The label travels with every row of /specializations/manage, so
        // saying what a post grants costs nothing. Changing it is a director's.
        const dialog = within(screen.getByRole('dialog'));
        expect(dialog.getByText('Працівник')).toBeInTheDocument();
        expect(dialog.queryByLabelText('Набір прав')).not.toBeInTheDocument();
    });
});
