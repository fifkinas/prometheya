import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import SpecializationsPanel from './SpecializationsPanel';
import {
    staffApi,
    type ManagedSpecialization,
    type PostDeletionRequest,
    type PostRights,
    type SystemRolesPayload,
} from '@/api/staff.api';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getSpecializationDictionary: vi.fn(),
        getPostDictionary: vi.fn(),
        createSpecialization: vi.fn(),
        setSpecializationGroup: vi.fn(),
        setSpecializationGroupDefault: vi.fn(),
        setSpecializationRetired: vi.fn(),
        setSpecializationRate: vi.fn(),
        setSpecializationTraineeDays: vi.fn(),
        reorderSpecializations: vi.fn(),
        getPostRights: vi.fn(),
        updatePostRights: vi.fn(),
        getSystemRoles: vi.fn(),
        createSystemRole: vi.fn(),
        updateSystemRole: vi.fn(),
        deleteSystemRole: vi.fn(),
        getPostRequests: vi.fn(),
        requestPostDeletion: vi.fn(),
        decidePostRequest: vi.fn(),
    },
}));

// The roster behind «Права як у → Конкретна людина». Mocked at the hook: the
// panel only needs to know it is asked for, and when.
vi.mock('@/features/staff/api/staffQueries', () => ({
    useStaffQuery: vi.fn(() => ({ data: [] })),
}));

// The group names the server ships beside the dictionary («Р-20»).
const GROUPS = [
    { code: 'solderer', label: 'Паяльщики' },
    { code: 'welder', label: 'Зварники' },
    { code: 'handyman', label: 'Різноробочі' },
    { code: 'feeder', label: 'Фідери' },
    { code: 'management', label: 'Керівництво' },
];

function renderPanel(
    props: { canEditBundles?: boolean; canManageSystem?: boolean; canManageRates?: boolean } = {},
) {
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
    // A holder of the rules unless a test says otherwise («БХ-2c»).
    return render(<SpecializationsPanel canManageRates {...props} />, { wrapper });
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
        // A system bundle unless a test says otherwise: the post bundles only
        // arrive when the panel asks for them («Л-2d», fix 2).
        is_post_base: false,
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

/** One ask about a post, as GET /admin/post-requests ships it («Р-16»). */
function postRequest(over: Partial<PostDeletionRequest> = {}): PostDeletionRequest {
    return {
        id: 41,
        spec_code: 'solderer',
        spec_label: 'Паяльщик',
        requested_by_name: 'Шпак Жанна Іванівна',
        reason: 'Дубль посади «Паяльщик»',
        status: 'open',
        created_at: '2026-09-25T10:15:00+03:00',
        decided_by_name: null,
        decided_at: null,
        decision_note: null,
        ...over,
    };
}

/** The dictionary of the first test, as a viewer of a given rank reads it. */
function dictionaryAs(options: { mayRetire: boolean; firstMayEdit?: boolean }) {
    const rows: ManagedSpecialization[] = [
        {
            id: 1,
            value: 'solderer',
            label: 'Паяльщик',
            is_retired: false,
            pay_rate_id: 1,
            pay_rate_label: 'Висока',
            pay_rate_amount: 180,
            display_order: 1,
            holders: 7,
            group_code: 'solderer',
            is_group_default: true,
            may_edit: options.firstMayEdit ?? true,
        },
        {
            id: 2,
            value: 'мотальник',
            label: 'мотальник',
            is_retired: true,
            pay_rate_id: 2,
            pay_rate_label: 'Звичайна',
            pay_rate_amount: 150,
            display_order: 2,
            holders: 0,
            group_code: null,
            is_group_default: false,
            may_edit: true,
        },
    ];
    vi.mocked(staffApi.getPostDictionary).mockResolvedValue({
        groups: GROUPS,
        mayRetire: options.mayRetire,
        rows,
        payRates: [
            { id: 1, label: 'Висока', amount: 180, is_default: false },
            { id: 2, label: 'Звичайна', amount: 150, is_default: true },
        ],
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getPostRequests).mockResolvedValue({ open: [], decided: [] });
    vi.mocked(useStaffQuery).mockReturnValue({ data: [] } as unknown as ReturnType<
        typeof useStaffQuery
    >);
    vi.mocked(staffApi.getPostDictionary).mockResolvedValue({
        groups: GROUPS,
        mayRetire: true,
        payRates: [
            { id: 1, label: 'Висока', amount: 180, is_default: false },
            { id: 2, label: 'Звичайна', amount: 150, is_default: true },
        ],
        rows: [
            {
                id: 1,
                value: 'solderer',
                label: 'Паяльщик',
                is_retired: false,
                pay_rate_id: 1,
                pay_rate_label: 'Висока',
                pay_rate_amount: 180,
                display_order: 1,
                holders: 7,
                group_code: 'solderer',
                is_group_default: true,
            },
            {
                id: 2,
                value: 'мотальник',
                label: 'мотальник',
                is_retired: true,
                pay_rate_id: 2,
                pay_rate_label: 'Звичайна',
                pay_rate_amount: 150,
                display_order: 2,
                holders: 0,
                group_code: null,
                is_group_default: false,
            },
        ],
    });
    // The org chart «Ж-1b» leaves behind, plus one bundle the plant invented.
    // Deliberately handed over out of order, and with the two top bundles
    // sharing a rank: sorting by rank alone would leave that pair to the
    // array's own order, which is the defect display_order was added to settle.
    vi.mocked(staffApi.getSystemRoles).mockResolvedValue(
        rolesPayload([
            bundle({ role: 'sub_admin', label: 'Бригадир', rank: 3, display_order: 40 }),
            bundle({
                role: 'super_admin',
                label: 'Директор',
                rank: 6,
                display_order: 20,
                is_management: true,
                long_session: true,
                is_protected: true,
                locked_permissions: ['manage_system'],
                permissions: [{ code: 'manage_system', label: 'Керує системою' }],
            }),
            bundle(),
            bundle({
                role: 'shift_lead',
                label: 'Керівник зміни',
                rank: 5,
                display_order: 35,
                is_management: true,
                long_session: true,
            }),
            bundle({
                role: 'programmer',
                label: 'Програміст',
                rank: 6,
                display_order: 30,
                is_management: true,
                long_session: true,
                permissions: [{ code: 'manage_system', label: 'Керує системою' }],
            }),
            bundle({ role: 'hr', label: 'HR-Менеджер', rank: 4, display_order: 50 }),
            bundle({ role: 'senior', label: 'Старший (вхід без QR)', rank: 1, display_order: 60 }),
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

        expect(await screen.findByText('Паяльщик', { selector: 'span' })).toBeInTheDocument();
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

    it('moves a post to another rate of the list through its Select («Щ»)', async () => {
        vi.mocked(staffApi.setSpecializationRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        const select = await screen.findByLabelText('Ставка посади: мотальник');
        expect(select).toHaveValue('2');
        expect(screen.getByLabelText('Ставка посади: Паяльщик')).toHaveValue('1');

        await userEvent.selectOptions(select, '1');

        await waitFor(() => {
            expect(staffApi.setSpecializationRate).toHaveBeenCalledWith(2, 1);
        });
    });

    it('creates a post on a chosen rate, the default when none is chosen', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'фрезерувальник', label: 'Фрезерувальник' },
        });
        renderPanel();

        expect(
            await screen.findByRole('option', { name: /^Звичайна .*\(типова\)$/ }),
        ).toBeInTheDocument();
        const rate = screen.getByLabelText('Ставка');
        await userEvent.type(screen.getByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.selectOptions(rate, '1');
        await userEvent.click(screen.getByRole('button', { name: /Додати$/ }));

        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith(
                'Фрезерувальник',
                expect.objectContaining({ payRateId: 1 }),
            );
        });
    });

    it('draws the rates disabled with the reason, and sends none, without the rules («БХ-2c»)', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'фрезерувальник', label: 'Фрезерувальник' },
        });
        renderPanel({ canManageRates: false });

        const row = await screen.findByLabelText('Ставка посади: мотальник');
        // Disabled, never hidden: the keeper of posts still sees the rate.
        expect(row).toBeDisabled();
        expect(row).toHaveValue('2');
        expect(row).toHaveAccessibleDescription(RATES_LOCKED_REASON);
        const form = screen.getByLabelText('Ставка');
        expect(form).toBeDisabled();
        expect(form).toHaveAccessibleDescription(RATES_LOCKED_REASON);

        await userEvent.type(screen.getByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.click(screen.getByRole('button', { name: /Додати$/ }));

        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', {});
        });
        expect(staffApi.setSpecializationRate).not.toHaveBeenCalled();
    });

    it('keeps the rates live for a holder of the rules', async () => {
        renderPanel({ canManageRates: true });

        const row = await screen.findByLabelText('Ставка посади: мотальник');
        expect(row).toBeEnabled();
        expect(row).not.toHaveAccessibleDescription(RATES_LOCKED_REASON);
        expect(screen.getByLabelText('Ставка')).toBeEnabled();
        expect(screen.queryByText(RATES_LOCKED_REASON)).not.toBeInTheDocument();
    });

    it('creates a post from the trimmed name alone — rights are a second act', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'фрезерувальник', label: 'Фрезерувальник' },
        });
        renderPanel();

        await userEvent.type(
            await screen.findByLabelText('Назва нової посади'),
            '  Фрезерувальник  ',
        );
        await userEvent.click(screen.getByRole('button', { name: /Додати$/ }));

        // No bundle argument (D1): the server clones «Працівник» itself, and
        // MANAGE_POSTS alone must not be able to assemble authority.
        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', {});
        });
    });

    it('offers no bundle picker anywhere — the post owns its rights (D1)', async () => {
        renderPanel();

        await screen.findByRole('button', { name: /Контролери якості/ });
        expect(screen.queryByLabelText('Набір прав для нової посади')).not.toBeInTheDocument();
        // Instead every row carries the door to the post's own rights.
        expect(screen.getByRole('button', { name: 'Права посади: Паяльщик' })).toBeInTheDocument();
    });

    it('refuses a blank name without calling the API', async () => {
        renderPanel();

        await screen.findByText('Паяльщик', { selector: 'span' });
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

    it('opens the info modal with the holders count and the door to the rights', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));

        expect(screen.getByText('Осіб на посаді')).toBeInTheDocument();
        expect(screen.getByText('7')).toBeInTheDocument();
        // No bundle Select since D1 — the modal points at «Права посади».
        const dialog = within(screen.getByRole('dialog'));
        expect(dialog.getByText(/^Висока - 180/)).toBeInTheDocument();
        expect(dialog.getByRole('button', { name: /Права посади/ })).toBeInTheDocument();
    });
});

/**
 * «Права посади» — the post's own bundle, edited as the post's property (D1).
 * The dialog reads GET /admin/specializations/{id}/permissions fresh and saves
 * through PUT on the same route; the machinery behind it is role_service.
 */
describe('SpecializationsPanel post rights', () => {
    const postRights = (over: Partial<PostRights> = {}): PostRights => ({
        spec_id: 1,
        spec_code: 'solderer',
        role_code: 'post_1',
        rank: 0,
        is_management: false,
        long_session: false,
        holders: 7,
        permissions: ['print_labels'],
        all_permissions: [
            { code: 'print_labels', label: 'Друкує етикетки' },
            { code: 'manage_system', label: 'Керує системою' },
            { code: 'delete_workers', label: 'Видаляє працівників' },
        ],
        viewer_permissions: ['print_labels', 'manage_system'],
        // A writer unless a test says otherwise («Л-2d», fix 1): the reader
        // who is not one is the HR manager, and she gets her own case below.
        editable: true,
        refusal: null,
        on_post: 0,
        plain_rights: ['print_labels', 'view_own_logs'],
        ...over,
    });

    it('says who gives the post, in the server’s words (rule 10, «Ж-14»)', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(
            postRights({ appointed_by: { plain: true, text: 'Призначає кадровик' } }),
        );
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );

        expect(await screen.findByText('Призначає кадровик')).toBeInTheDocument();
        expect(screen.getByText('Хто призначає:')).toBeInTheDocument();
    });

    it('asks before a save that takes a plain post off the HR officer’s list', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(
            postRights({
                holders: 0,
                on_post: 12,
                appointed_by: { plain: true, text: 'Призначає кадровик' },
            }),
        );
        vi.mocked(staffApi.updatePostRights).mockResolvedValue({
            status: 'success',
            data: { code: 'post_1', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );
        await userEvent.click(await screen.findByRole('switch', { name: /Керує системою/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(
                'Після цього посаду «Паяльщик» призначатимуть лише керівники - у кадровика вона зникне зі списку. Людей на посаді: 12.',
            ),
        ).toBeInTheDocument();
        expect(staffApi.updatePostRights).not.toHaveBeenCalled();

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти права' }));
        await waitFor(() => expect(staffApi.updatePostRights).toHaveBeenCalled());
    });

    it('saves without that question while the post stays plain', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(
            postRights({
                holders: 0,
                on_post: 12,
                appointed_by: { plain: true, text: 'Призначає кадровик' },
            }),
        );
        vi.mocked(staffApi.updatePostRights).mockResolvedValue({
            status: 'success',
            data: { code: 'post_1', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );
        await userEvent.click(await screen.findByRole('switch', { name: /Друкує етикетки/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(staffApi.updatePostRights).toHaveBeenCalledWith(1, {
                rank: 0,
                permissions: [],
                is_management: false,
                long_session: false,
            }),
        );
        expect(screen.queryByText(/призначатимуть лише керівники/)).not.toBeInTheDocument();
    });

    it('saves the edited set through the post’s own route', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(postRights());
        vi.mocked(staffApi.updatePostRights).mockResolvedValue({
            status: 'success',
            data: { code: 'post_1', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );
        await userEvent.click(await screen.findByRole('switch', { name: /Керує системою/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updatePostRights).toHaveBeenCalledWith(1, {
                rank: 0,
                permissions: ['print_labels', 'manage_system'],
                is_management: false,
                long_session: false,
            });
        });
    });

    it('greys out a right the viewer does not hold themselves', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(postRights());
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );

        expect(await screen.findByRole('switch', { name: /Друкує етикетки/ })).toBeEnabled();
        expect(screen.getByRole('switch', { name: /Видаляє працівників/ })).toBeDisabled();
    });

    it('asks out loud before a save that takes rights off the post’s wearers', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue(postRights());
        vi.mocked(staffApi.updatePostRights).mockResolvedValue({
            status: 'success',
            data: { code: 'post_1', changed: true, sessions_ended: 7, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );
        await userEvent.click(await screen.findByRole('switch', { name: /Друкує етикетки/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        // The confirm names the rights and the people about to be logged out.
        expect(await screen.findByText(/Осіб із цими правами: 7/)).toBeInTheDocument();
        expect(staffApi.updatePostRights).not.toHaveBeenCalled();

        await userEvent.click(screen.getByRole('button', { name: 'Забрати права' }));
        await waitFor(() => expect(staffApi.updatePostRights).toHaveBeenCalled());
    });

    it('narrows the post’s panel to the sections left ticked («Р-16»)', async () => {
        const panelRights = ['access_control_panel', 'manage_printers', 'view_action_logs'];
        vi.mocked(staffApi.getPostRights).mockResolvedValue(
            postRights({
                rank: 4,
                permissions: panelRights,
                all_permissions: [
                    { code: 'access_control_panel', label: 'Відкриває панель керування' },
                    { code: 'manage_printers', label: 'Керує принтерами' },
                    { code: 'view_action_logs', label: 'Читає журнал дій' },
                ],
                viewer_permissions: panelRights,
            }),
        );
        vi.mocked(staffApi.updatePostRights).mockResolvedValue({
            status: 'success',
            data: { code: 'post_1', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );
        await userEvent.click(
            await screen.findByRole('switch', { name: /Усі, які відкривають права/ }),
        );
        // Anchored: the «Усі…» switch's own name carries the section names,
        // and the right «Читає журнал дій» sits in the matrix above.
        await userEvent.click(screen.getByRole('switch', { name: /^Журнал/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updatePostRights).toHaveBeenCalledWith(1, {
                rank: 4,
                permissions: panelRights,
                is_management: false,
                long_session: false,
                control_panel_sections: ['printers'],
            });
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

        // Read top to bottom this list IS the org chart, which is the whole of
        // what «Ж-1b» was for: «Директор», then «Програміст» level with him,
        // then «Керівник зміни» a step down, and «Працівник» at the foot.
        //
        // Anchored, and never a loose match on «Керівник»: the row's
        // accessible name is the label followed by its badges and counters, so
        // a plain string cannot match it at all — and a loose pattern would now
        // find «Керівник зміни» too and make getByRole throw on the pair.
        const director = await screen.findByRole('button', { name: /^Директор/ });
        const shiftLead = screen.getByRole('button', { name: /^Керівник зміни/ });
        const worker = screen.getByRole('button', { name: /^Працівник/ });
        expect(director.compareDocumentPosition(shiftLead)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        expect(shiftLead.compareDocumentPosition(worker)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });

    it('opens the break-glass bundle for editing but bolts down its repair kit', async () => {
        // It used to open read-only in full. The owner, 21.08.2026, wanted the
        // checkboxes; what stays fixed is the pair without which the recovery
        // account cannot reach the screen that would put the rest back. The
        // bundle is `super_admin` and reads «Директор» since «Ж-1b» — the code
        // and the protection did not move, only the word.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /^Директор/ }));

        expect(screen.getByText(/аварійний доступ до системи/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Керує системою/ })).toBeDisabled();
        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeEnabled();
    });

    it('names the bundle it is warning about instead of a hardcoded label', async () => {
        // The sentence used to open with the literal «Керівник», which the
        // rename would have left standing over a row titled «Директор» — and
        // a director may rename it again tomorrow from this very dialog.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /^Директор/ }));

        expect(screen.getByText(/«Директор» - аварійний доступ до системи/)).toBeInTheDocument();
    });

    it('lets a director edit a bundle standing on their own step', async () => {
        // «Програміст» is rank 6 and so is the director reading it. The guard
        // demanded strictly below, which is one step stricter than the ladder
        // the same system applies to people — and that is the whole complaint.
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /^Програміст/ }));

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

    it('sends null when a narrowed bundle is opened back to every section («Р-16»)', async () => {
        vi.mocked(staffApi.getSystemRoles).mockResolvedValue(
            rolesPayload([
                bundle({
                    role: 'testers',
                    label: 'Контролери якості',
                    rank: 2,
                    is_builtin: false,
                    control_panel_sections: ['main'],
                    permissions: [
                        { code: 'access_control_panel', label: 'Відкриває панель керування' },
                        { code: 'view_all_logs', label: 'Бачить явку і виробіток усіх' },
                    ],
                }),
            ]),
        );
        vi.mocked(staffApi.updateSystemRole).mockResolvedValue({
            status: 'success',
            data: { code: 'testers', changed: true, sessions_ended: 0, session_refreshed: false },
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Контролери якості/ }));
        await userEvent.click(screen.getByRole('switch', { name: /Усі, які відкривають права/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(staffApi.updateSystemRole).toHaveBeenCalledWith('testers', {
                label: 'Контролери якості',
                rank: 2,
                permissions: ['access_control_panel', 'view_all_logs'],
                is_management: false,
                long_session: false,
                control_panel_sections: null,
            });
        });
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
        expect(await screen.findByText('Паяльщик', { selector: 'span' })).toBeInTheDocument();
        expect(staffApi.getSystemRoles).not.toHaveBeenCalled();
    });

    it('drops the bundles section rather than hiding it', async () => {
        renderPanel({ canEditBundles: false });

        await screen.findByText('Паяльщик', { selector: 'span' });
        expect(screen.queryByText('Системні ролі (набори прав)')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Додати набір прав' })).not.toBeInTheDocument();
        // With the query disabled the list would be empty, and an empty list
        // announcing that the rights map failed to load is worse than no list.
        expect(screen.queryByText('Набори прав не завантажилися')).not.toBeInTheDocument();
    });

    it('creates a post, and its rights still open for reading', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'фрезерувальник', label: 'Фрезерувальник' },
        });
        renderPanel({ canEditBundles: false });

        await screen.findByText('Паяльщик', { selector: 'span' });
        // «Л-2d», fix 1 opened this door: the rights of a post are read by
        // whoever keeps the posts, and written by «Директор». Hiding the
        // button hid the rights of a post from the one person whose whole job
        // is posts.
        expect(screen.getByRole('button', { name: 'Права посади: Паяльщик' })).toBeInTheDocument();

        await userEvent.type(screen.getByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));

        // The new post starts on the server's own clone of «Працівник» — the
        // least privileged thing in the system.
        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', {});
        });
    });

    it('opens the post’s rights greyed, with the server’s sentence and no «Зберегти»', async () => {
        vi.mocked(staffApi.getPostRights).mockResolvedValue({
            spec_id: 1,
            spec_code: 'solderer',
            role_code: 'post_1',
            rank: 2,
            is_management: false,
            long_session: false,
            holders: 7,
            permissions: ['print_labels'],
            all_permissions: [{ code: 'print_labels', label: 'Друкує етикетки' }],
            viewer_permissions: ['print_labels'],
            on_post: 0,
            plain_rights: ['print_labels', 'view_own_logs'],
            editable: false,
            refusal: 'Права посади змінює «Директор». Ви бачите їх лише для перегляду.',
        });
        renderPanel({ canEditBundles: false });

        await userEvent.click(
            await screen.findByRole('button', { name: 'Права посади: Паяльщик' }),
        );

        const dialog = within(screen.getByRole('dialog'));
        expect(await dialog.findByText(/змінює «Директор»/)).toBeInTheDocument();
        // The level is a line, not a dropdown: this reader never fetched the
        // bundle list, so the steps of a Select would have no names.
        expect(dialog.getByText('Рівень:')).toBeInTheDocument();
        expect(dialog.queryByLabelText('Рівень')).not.toBeInTheDocument();
        expect(dialog.getByRole('switch', { name: /Друкує етикетки/ })).toBeDisabled();
        expect(dialog.queryByRole('button', { name: 'Зберегти' })).not.toBeInTheDocument();
    });

    it('offers the rights of the post from the info dialog too', async () => {
        renderPanel({ canEditBundles: false });

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));

        const dialog = within(screen.getByRole('dialog'));
        expect(dialog.getByRole('button', { name: /Права посади/ })).toBeInTheDocument();
    });
});

describe('SpecializationsPanel — groups and «Права як у» («Р-20»)', () => {
    it('files each post under its group on the row', async () => {
        renderPanel();

        expect(await screen.findByText('Паяльщики · типова посада групи')).toBeInTheDocument();
        expect(screen.getByText('Група не задана')).toBeInTheDocument();
    });

    it('sends the group and a post to copy with the new post', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'frezeruvalnyk', label: 'Фрезерувальник' },
        });
        renderPanel();

        await userEvent.type(await screen.findByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.selectOptions(screen.getByLabelText('Група'), 'welder');
        await userEvent.selectOptions(screen.getByLabelText('Права як у'), 'post:solderer');
        expect(
            screen.getByText('Посада отримає рівень і всі права посади «Паяльщик».'),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));

        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', {
                groupCode: 'welder',
                rightsFromPost: 'solderer',
            });
        });
    });

    it('asks for the roster only for «Конкретна людина», and needs somebody picked', async () => {
        vi.mocked(useStaffQuery).mockImplementation(
            (enabled = true) =>
                ({
                    data: enabled
                        ? [{ id: 42, full_name: 'Коваль Ірина', unique_code: '031' }]
                        : [],
                }) as unknown as ReturnType<typeof useStaffQuery>,
        );
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'frezeruvalnyk', label: 'Фрезерувальник' },
        });
        renderPanel();

        await userEvent.type(await screen.findByLabelText('Назва нової посади'), 'Фрезерувальник');
        expect(vi.mocked(useStaffQuery)).toHaveBeenLastCalledWith(false);

        await userEvent.selectOptions(screen.getByLabelText('Права як у'), 'person');
        expect(vi.mocked(useStaffQuery)).toHaveBeenLastCalledWith(true);
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));
        expect(await screen.findByText('Оберіть людину, чиї права скопіювати')).toBeInTheDocument();
        expect(staffApi.createSpecialization).not.toHaveBeenCalled();

        await userEvent.selectOptions(screen.getByLabelText('Людина'), '42');
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));
        await waitFor(() => {
            expect(staffApi.createSpecialization).toHaveBeenCalledWith('Фрезерувальник', {
                rightsFromWorker: 42,
            });
        });
    });

    it('takes a MANAGE_SYSTEM holder straight to the new post’s rights', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({
            status: 'success',
            data: { id: 3, value: 'frezeruvalnyk', label: 'Фрезерувальник' },
        });
        renderPanel({ canManageSystem: true });

        await userEvent.type(await screen.findByLabelText('Назва нової посади'), 'Фрезерувальник');
        await userEvent.click(screen.getByRole('button', { name: 'Додати' }));

        await waitFor(() => {
            expect(staffApi.getPostRights).toHaveBeenCalledWith(3);
        });
    });

    it('moves a post to another group and takes the default mark off it', async () => {
        vi.mocked(staffApi.setSpecializationGroup).mockResolvedValue({ status: 'success' });
        vi.mocked(staffApi.setSpecializationGroupDefault).mockResolvedValue({
            status: 'success',
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));
        const dialog = within(screen.getByRole('dialog'));

        await userEvent.selectOptions(dialog.getByLabelText('Група посади'), 'welder');
        await waitFor(() => {
            expect(staffApi.setSpecializationGroup).toHaveBeenCalledWith(1, 'welder');
        });

        const mark = dialog.getByRole('switch', { name: /^Типова посада групи/ });
        expect(mark).toBeChecked();
        await userEvent.click(mark);
        await waitFor(() => {
            expect(staffApi.setSpecializationGroupDefault).toHaveBeenCalledWith(1, false);
        });
    });

    it('says why a post without a group cannot be the default', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: мотальник' }));
        const dialog = within(screen.getByRole('dialog'));

        expect(dialog.getByRole('switch', { name: /^Типова посада групи/ })).toBeDisabled();
        expect(dialog.getByText(/Спершу оберіть групу/)).toBeInTheDocument();
    });
});

/**
 * «Запросити видалення» («Р-16», the owner's answers of 25.09.2026): a post is
 * never deleted, an accepted ask retires it, and only rank 5 and above retire
 * or answer. The ladder beside it: a post at or above the viewer's own rank is
 * read, not edited.
 */
describe('SpecializationsPanel — post requests («Р-16»)', () => {
    it('below rank 5 the retire becomes an ask with a reason', async () => {
        dictionaryAs({ mayRetire: false });
        vi.mocked(staffApi.requestPostDeletion).mockResolvedValue({ status: 'success' });
        renderPanel();

        await screen.findByText('Паяльщик', { selector: 'span' });
        expect(screen.queryByRole('button', { name: 'Вивести' })).not.toBeInTheDocument();
        // A retired post is not asked about, and not restored from below.
        expect(screen.queryByRole('button', { name: 'Повернути' })).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Запросити видалення' }));
        const send = screen.getByRole('button', { name: 'Надіслати запит' });
        expect(send).toBeDisabled();
        await userEvent.type(screen.getByLabelText('Чому посаду варто прибрати'), 'Дубль посади');
        await userEvent.click(send);

        await waitFor(() => {
            expect(staffApi.requestPostDeletion).toHaveBeenCalledWith(1, 'Дубль посади');
        });
    });

    it('an open ask says who waits for whom, and offers no second ask', async () => {
        dictionaryAs({ mayRetire: false });
        vi.mocked(staffApi.getPostRequests).mockResolvedValue({
            open: [postRequest()],
            decided: [],
        });
        renderPanel();

        expect(await screen.findByText(/Дубль посади «Паяльщик»/)).toBeInTheDocument();
        expect(screen.getByText(/Шпак Жанна Іванівна/)).toBeInTheDocument();
        expect(
            screen.getByText('Чекає на рішення керівника зміни або директора.'),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Запросити видалення' }),
        ).not.toBeInTheDocument();
    });

    it('rank 5 accepts in the row, and the answer retires the post', async () => {
        dictionaryAs({ mayRetire: true });
        vi.mocked(staffApi.getPostRequests).mockResolvedValue({
            open: [postRequest()],
            decided: [],
        });
        vi.mocked(staffApi.decidePostRequest).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Прийняти запит і вивести посаду «Паяльщик» з ужитку',
            }),
        );

        await waitFor(() => {
            expect(staffApi.decidePostRequest).toHaveBeenCalledWith(41, true, null);
        });
    });

    it('a decline carries its line to the person who asked', async () => {
        dictionaryAs({ mayRetire: true });
        vi.mocked(staffApi.getPostRequests).mockResolvedValue({
            open: [postRequest()],
            decided: [],
        });
        vi.mocked(staffApi.decidePostRequest).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Відхилити' }));
        const decline = screen.getByRole('button', { name: 'Відхилити запит' });
        expect(decline).toBeDisabled();
        await userEvent.type(
            screen.getByLabelText(/Чому відхилено/),
            'Посада ще потрібна на складі',
        );
        await userEvent.click(decline);

        await waitFor(() => {
            expect(staffApi.decidePostRequest).toHaveBeenCalledWith(
                41,
                false,
                'Посада ще потрібна на складі',
            );
        });
    });

    it('an answered ask stays under its post, with who answered and why', async () => {
        dictionaryAs({ mayRetire: false });
        vi.mocked(staffApi.getPostRequests).mockResolvedValue({
            open: [],
            decided: [
                postRequest({
                    status: 'declined',
                    decided_by_name: 'Директор Тест',
                    decided_at: '2026-09-24T09:00:00+03:00',
                    decision_note: 'Посада ще потрібна',
                }),
            ],
        });
        renderPanel();

        expect(
            await screen.findByText(
                'Запит на видалення відхилено 24.09, вирішив(ла) Директор Тест: Посада ще потрібна',
            ),
        ).toBeInTheDocument();
    });

    it('a post at or above the viewer is read, not edited', async () => {
        dictionaryAs({ mayRetire: true, firstMayEdit: false });
        renderPanel();

        await screen.findByText('Паяльщик', { selector: 'span' });
        expect(screen.getByLabelText('Ставка посади: Паяльщик')).toBeDisabled();
        expect(screen.getByText('Змінює той, хто стоїть вище за рівнем')).toBeInTheDocument();
        // The only active post is the one above the viewer, so no «Вивести»;
        // the retired one below is still restorable.
        expect(screen.queryByRole('button', { name: 'Вивести' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Повернути' })).toBeInTheDocument();
    });
});

/** «Э-1»: a trainee post carries its own number of marked days. */
describe('SpecializationsPanel trainee days', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getPostDictionary).mockResolvedValue({
            groups: GROUPS,
            mayRetire: true,
            payRates: [{ id: 2, label: 'Звичайна', amount: 150, is_default: true }],
            rows: [
                {
                    id: 1,
                    value: 'solderer',
                    label: 'Паяльщик',
                    is_retired: false,
                    pay_rate_id: 2,
                    pay_rate_label: 'Звичайна',
                    pay_rate_amount: 150,
                    display_order: 1,
                    holders: 7,
                    group_code: 'solderer',
                    is_group_default: true,
                    is_trainee: false,
                    trainee_days: 5,
                },
                {
                    id: 3,
                    value: 'стажер-паяльщик',
                    label: 'Стажер-паяльщик',
                    is_retired: false,
                    pay_rate_id: 2,
                    pay_rate_label: 'Звичайна',
                    pay_rate_amount: 150,
                    display_order: 2,
                    holders: 2,
                    group_code: 'solderer',
                    is_group_default: false,
                    is_trainee: true,
                    trainee_days: 7,
                },
            ],
        });
    });

    it('draws the field on a trainee post only', async () => {
        renderPanel();

        expect(await screen.findByLabelText('Днів стажування: Стажер-паяльщик')).toHaveValue(7);
        expect(screen.queryByLabelText('Днів стажування: Паяльщик')).not.toBeInTheDocument();
    });

    it('saves a new number when the field is left', async () => {
        vi.mocked(staffApi.setSpecializationTraineeDays).mockResolvedValue({ status: 'success' });
        renderPanel();

        const field = await screen.findByLabelText('Днів стажування: Стажер-паяльщик');
        await userEvent.clear(field);
        await userEvent.type(field, '10');
        await userEvent.tab();

        await waitFor(() => {
            expect(staffApi.setSpecializationTraineeDays).toHaveBeenCalledWith(3, 10);
        });
    });

    it('names a number out of range and never sends it', async () => {
        renderPanel();

        const field = await screen.findByLabelText('Днів стажування: Стажер-паяльщик');
        await userEvent.clear(field);
        await userEvent.type(field, '61');
        await userEvent.tab();

        expect(screen.getByText('Від 1 до 60')).toBeInTheDocument();
        expect(staffApi.setSpecializationTraineeDays).not.toHaveBeenCalled();
    });

    it('shows the days in the post info on a trainee post', async () => {
        renderPanel();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Про посаду: Стажер-паяльщик' }),
        );

        const dialog = within(screen.getByRole('dialog'));
        expect(dialog.getByText('Днів стажування')).toBeInTheDocument();
        expect(dialog.getByText('7')).toBeInTheDocument();
    });
});
