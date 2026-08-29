import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import WorkerDossierModal from './WorkerDossierModal';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi, type SystemRolesPayload } from '@/api/staff.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getAttendanceHistory: vi.fn(),
        overrideDayAttendance: vi.fn(),
        resetWorkerAttendance: vi.fn(),
    },
}));
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        setWorkerElite: vi.fn(),
        updateWorkerRole: vi.fn(),
        updateWorkerProfile: vi.fn(),
        changeWorkerPassword: vi.fn(),
        resetWorkerPassword: vi.fn(),
        getWorkerContacts: vi.fn(),
        uploadWorkerPhoto: vi.fn(),
        deleteWorkerPhoto: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getSpecializations: vi.fn(),
        getSpecializationDictionary: vi.fn(),
        getSystemRoles: vi.fn(),
    },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { deleteWorker: vi.fn() },
}));

const worker: StaffMember = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: '007',
    specialization: 'solderer',
    system_role: 'worker',
    is_elite: false,
    is_hidden: false,
    is_hidden_from_status: false,
} as StaffMember;

/** One foreman's mark, so the correction form has something to seed from. */
const liveAttendance = [
    {
        worker_id: 7,
        worker_name: 'Тестовий Працівник',
        specialization: 'solderer',
        has_conflict: false,
        marks: [
            {
                att_id: 42,
                foreman: 'Бригадир Один',
                is_present: true,
                hours: 9,
                minutes: 0,
                live_hours: 9,
                live_minutes: 0,
                absence_reason: null,
            },
        ],
    },
];

function renderDossier(
    overrides: {
        worker?: StaffMember;
        canGrantElite?: boolean;
        canAssignRoles?: boolean;
        canEditContacts?: boolean;
        canOverrideAttendance?: boolean;
        canSeePay?: boolean;
        canArchive?: boolean;
        canDelete?: boolean;
        viewerRole?: string;
        /** Set to the subject's own code to render their own dossier. */
        viewerCode?: string | null;
    } = {},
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
    return render(
        <WorkerDossierModal
            worker={overrides.worker ?? worker}
            canGrantElite={overrides.canGrantElite ?? false}
            canAssignRoles={overrides.canAssignRoles ?? overrides.canGrantElite ?? false}
            canEditContacts={overrides.canEditContacts ?? false}
            canOverrideAttendance={overrides.canOverrideAttendance ?? true}
            canSeePay={overrides.canSeePay ?? false}
            canArchive={overrides.canArchive ?? true}
            canDelete={overrides.canDelete ?? true}
            viewerCode={overrides.viewerCode ?? null}
            viewerRole={overrides.viewerRole ?? 'super_admin'}
            onClose={vi.fn()}
            loadData={vi.fn()}
            liveAttendance={liveAttendance}
            liveShifts={[]}
            attDate="2026-08-14"
        />,
        { wrapper },
    );
}

/**
 * Moves to one of the dossier's tabs.
 *
 * It opens on «Дані», so everything the other two carry is one click away.
 * Which tab is open is remembered in localStorage — hence the clear in
 * `beforeEach`: without it the tab one test left open would decide what the
 * next one renders.
 */
async function showTab(name: 'Дані' | 'Явка' | 'Права') {
    await userEvent.click(await screen.findByRole('tab', { name }));
}

/** One «набір прав» as GET /admin/roles ships it. */
function bundle(over: Partial<SystemRolesPayload['data'][number]> = {}) {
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
        permissions: [],
        ...over,
    };
}

/** The bundles as the server sends them — the dossier reads its ladder here. */
const SERVER_ROLES: SystemRolesPayload = {
    status: 'success',
    data: [
        // The top tier opens the panel by role, and that is what makes
        // `is_elite` dead weight on it — see the access tests below.
        //
        // A bundle the plant invented, not a builtin: two roles CAN share the
        // top rank, and everything below depends on that being possible. It
        // used to be «Директор», which was a builtin until e5b2c8a41f36
        // retired it as a second name for «Керівник» — the tie it demonstrated
        // is real and had to be kept, so the fixture invents one.
        bundle({
            role: 'chief_engineer',
            label: 'Головний інженер',
            rank: 6,
            display_order: 15,
            is_management: true,
            long_session: true,
            permissions: [{ code: 'access_control_panel', label: 'Доступ до панелі' }],
        }),
        bundle({
            role: 'super_admin',
            label: 'Керівник',
            rank: 6,
            display_order: 20,
            is_management: true,
            long_session: true,
            permissions: [{ code: 'access_control_panel', label: 'Доступ до панелі' }],
        }),
        bundle({
            role: 'sub_admin',
            label: 'Бригадир',
            rank: 3,
            display_order: 40,
            is_management: true,
            long_session: true,
        }),
        bundle(),
    ],
    all_permissions: [{ code: 'print_labels', label: 'Друкує етикетки' }],
    viewer_rank: 6,
    viewer_permissions: ['print_labels', 'manage_system'],
    full_authority_rank: 6,
};

beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([]);
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({ phone: null, email: null });
    vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValue({
        version: 1,
        bg_removed: true,
        crop: { x: 0, y: 0, size: 100 },
    });
    vi.mocked(adminApi.deleteWorkerPhoto).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.getSystemRoles).mockResolvedValue(SERVER_ROLES);
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([
        {
            id: 1,
            value: 'solderer',
            label: 'Паяльник',
            is_retired: false,
            is_high_rate: true,
            display_order: 1,
            holders: 7,
            default_role_code: 'worker',
            default_role_label: 'Працівник',
        },
    ]);
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
});

describe('WorkerDossierModal change log', () => {
    it('lists who rewrote the day, newest first, with the backend wording', async () => {
        vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([
            {
                id: 2,
                work_date: '2026-08-14',
                actor_name: 'Директор Історії',
                action: 'override_all',
                details: 'перезаписав явку всіх бригадирів: відсутній (Прогул)',
                created_at: '2026-08-14T14:30:00+03:00',
            },
            {
                id: 1,
                work_date: '2026-08-14',
                actor_name: 'Директор Історії',
                action: 'reset',
                details: 'скинув явку (видалено відміток: 2)',
                created_at: '2026-08-14T14:00:00+03:00',
            },
        ]);
        renderDossier();
        await showTab('Явка');

        expect(await screen.findByText('Історія змін явки')).toBeInTheDocument();
        expect(
            screen.getByText('перезаписав явку всіх бригадирів: відсутній (Прогул)'),
        ).toBeInTheDocument();
        expect(screen.getByText('скинув явку (видалено відміток: 2)')).toBeInTheDocument();
    });

    it('hides the section entirely for a worker nobody has rewritten', async () => {
        renderDossier();
        await showTab('Явка');

        // The marks block renders — the change log must not.
        expect(await screen.findByText('Історія відміток (Сьогодні)')).toBeInTheDocument();
        expect(screen.queryByText('Історія змін явки')).not.toBeInTheDocument();
    });
});

/**
 * The top tier manages its own (owner decision, batch 6).
 *
 * One top-tier holder used to see another's dossier read-only: the role select
 * was hidden, the peer's own bundle was missing from every dropdown, and the
 * delete button was labelled «Творець» for every «Керівник». Only the very
 * first account is meant to be untouchable.
 */
describe('WorkerDossierModal role ladder', () => {
    const peerChief = { ...worker, id: 9, system_role: 'chief_engineer' };
    const founder = { ...worker, id: 1, system_role: 'super_admin' };

    it('lets the top tier change a peer at the same rank and offers all of it', async () => {
        renderDossier({ worker: peerChief, canGrantElite: true });
        await showTab('Права');

        // The ladder lives behind «Інші права…» since batch 10: the post gives
        // the rights, and the full list is for the case where it does not.
        await userEvent.click(await screen.findByRole('button', { name: 'Інші права…' }));

        const select = screen.getByDisplayValue('Головний інженер');
        expect(select).toBeEnabled();
        const options = [...select.querySelectorAll('option')].map((o) => o.textContent);
        expect(options).toContain('Головний інженер');
        expect(options).toContain('Керівник');
        expect(options).toContain('Працівник');
        // Highest first, and display_order — not rank — is what settles the
        // order of two bundles standing on the same step. Batch 10: the owner
        // reads this list as the hierarchy.
        expect(options.slice(0, 2)).toEqual(['Головний інженер', 'Керівник']);
        expect(options.at(-1)).toBe('Працівник');
    });

    it('still locks the section for a foreman looking at a peer foreman', async () => {
        const peerForeman = { ...worker, id: 11, system_role: 'sub_admin' };
        renderDossier({ worker: peerForeman, canGrantElite: true, viewerRole: 'sub_admin' });
        await showTab('Права');

        expect(await screen.findByText(/Права доступу/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Інші права…' })).not.toBeInTheDocument();
        expect(screen.getByText(/може змінити лише вищий керівник/)).toBeInTheDocument();
    });

    it('offers deletion for a peer but never for the very first account', async () => {
        const { unmount } = renderDossier({ worker: peerChief, canGrantElite: true });
        expect(await screen.findByRole('button', { name: 'Видалити' })).toBeEnabled();
        unmount();

        renderDossier({ worker: founder, canGrantElite: true });
        expect(await screen.findByRole('button', { name: 'Творець' })).toBeDisabled();
    });
});

/**
 * «Що означає тут директор (не активна)?» — the owner, batch 10.
 *
 * The suffix was computed, not stored: any post missing from «Довідник посад»
 * got it. Two unrelated situations shared the wording — a post the director
 * retired, and a management code the dictionary refuses to hold at all — and
 * both read as a broken row.
 */
describe('WorkerDossierModal post field', () => {
    it('names a management post as one, and refuses to hand it out', async () => {
        renderDossier({ worker: { ...worker, specialization: 'director' } });

        expect(
            await screen.findByRole('option', { name: 'Директор (керівна посада)' }),
        ).toBeDisabled();
        expect(
            screen.getByText(/Керівну посаду призначає системна роль, а не довідник/),
        ).toBeInTheDocument();
    });

    it('says plainly when the post was retired, which is a different thing', async () => {
        renderDossier({ worker: { ...worker, specialization: 'мотальник' } });

        expect(
            await screen.findByRole('option', { name: 'мотальник (виведена з ужитку)' }),
        ).toBeDisabled();
        // No management hint here: nothing about the system stops this post
        // being brought back — the director retired it and can un-retire it.
        expect(screen.queryByText(/Керівну посаду призначає/)).not.toBeInTheDocument();
    });
});

/**
 * The rights follow the post — batch 10, «одна ручка».
 *
 * Two fields that had to agree («Посада» and «Системна роль») were two ways to
 * get the same thing wrong. The post now carries a «набір прав», the dossier
 * says whether the person is actually on it, and the whole ladder stays folded
 * away for the one solderer who is also a foreman.
 */
describe('WorkerDossierModal rights follow the post', () => {
    it('says the rights come from the post when they do', async () => {
        renderDossier({ canGrantElite: true });
        await showTab('Права');

        expect(await screen.findByText('Права: за посадою — Працівник')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Застосувати права посади' }),
        ).not.toBeInTheDocument();
    });

    it('names the difference, and offers to close it in one click', async () => {
        vi.mocked(adminApi.updateWorkerRole).mockResolvedValue({
            status: 'success',
            system_role: 'worker',
            session_refreshed: false,
            needs_password: false,
        });
        // A solderer wearing a foreman's rights: the post says «Працівник».
        renderDossier({ worker: { ...worker, system_role: 'sub_admin' }, canGrantElite: true });
        await showTab('Права');

        expect(await screen.findByText('Права: Бригадир')).toBeInTheDocument();
        // findBy, not getBy: the post's bundle arrives with its own query, and
        // the rights line renders from the shipped fallback before it lands.
        expect(await screen.findByText(/за замовчуванням дає «Працівник»/)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Застосувати права посади' }));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити роль' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerRole).toHaveBeenCalledWith(7, 'worker');
        });
    });
});

/**
 * «Кнопка доступу до панелі керування не рабочая вообще» — the owner, batch 10.
 *
 * The endpoint was never broken. The client was: the switch sent its request
 * and then said nothing at all, so a grant and a refusal looked identical, and
 * a second impatient tap sent a second request. The other half of it lives in
 * MainTab, which used to hand this modal a StaffMember captured when the card
 * was clicked — see MainTab.test.tsx.
 */
describe('WorkerDossierModal control-panel access', () => {
    const foreman: StaffMember = { ...worker, id: 21, system_role: 'sub_admin' };
    // By name, not by role alone: the stealth section carries a switch of
    // its own («Поза рейтингом»), so a bare getByRole('switch') matches two.
    const eliteSwitch = () => screen.findByRole('switch', { name: /Доступ до Панелі керування/ });

    it('sends the grant and says out loud that it landed', async () => {
        vi.mocked(adminApi.setWorkerElite).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: foreman, canGrantElite: true });
        await showTab('Права');

        await userEvent.click(await eliteSwitch());

        await waitFor(() => {
            expect(adminApi.setWorkerElite).toHaveBeenCalledWith(21, true);
        });
        expect(await screen.findByText('Доступ до Панелі керування надано')).toBeInTheDocument();
    });

    it('revoking reports itself in its own words, not as a success either way', async () => {
        vi.mocked(adminApi.setWorkerElite).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: { ...foreman, is_elite: true }, canGrantElite: true });
        await showTab('Права');

        await userEvent.click(await eliteSwitch());

        await waitFor(() => {
            expect(adminApi.setWorkerElite).toHaveBeenCalledWith(21, false);
        });
        expect(await screen.findByText('Доступ до Панелі керування скасовано')).toBeInTheDocument();
    });

    it('locks while the request is in flight, so a second tap cannot race the first', async () => {
        // Never settles: the switch has to stay unusable until the server answers.
        vi.mocked(adminApi.setWorkerElite).mockReturnValue(new Promise(() => undefined));
        renderDossier({ worker: foreman, canGrantElite: true });
        await showTab('Права');

        await userEvent.click(await eliteSwitch());

        await waitFor(async () => {
            expect(await eliteSwitch()).toBeDisabled();
        });
        expect(adminApi.setWorkerElite).toHaveBeenCalledTimes(1);
    });

    // The rest of the same report, 19.08.2026: «написано, что у меня нет доступа».
    // Said by somebody standing inside the panel. The switch reads `is_elite`,
    // which core/security.py consults ONLY when the role has not already
    // granted the right — so on a «Керівник» it read «вимкнено», and flipping
    // it changed nothing at all.
    it('names the role as the source when the role already opens the panel', async () => {
        renderDossier({
            worker: { ...worker, id: 22, system_role: 'super_admin' },
            canGrantElite: true,
        });
        await showTab('Права');

        expect(
            await screen.findByText('Доступ до Панелі керування — за роллю «Керівник»'),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('switch', { name: /Доступ до Панелі керування/ }),
        ).not.toBeInTheDocument();
    });

    // And the case the switch exists for: a foreman whose role opens nothing,
    // handed the panel by name. That one is a real override and stays live.
    it('keeps the live switch for a role that opens nothing on its own', async () => {
        renderDossier({ worker: foreman, canGrantElite: true });
        await showTab('Права');

        expect(await eliteSwitch()).toBeEnabled();
        expect(screen.queryByText(/за роллю/)).not.toBeInTheDocument();
    });
});

/**
 * «Права» stopped being one right on 27.08.2026.
 *
 * The HR manager was raised to rank 4 so a foreman's card would open for her,
 * and the bundle on that card is part of the card. The only right that handed
 * a bundle out was manage_system — the audit log and the printer registry with
 * it — so `assign_roles` was split off it. The tab now opens on either right,
 * and each block inside answers to its own.
 */
describe('WorkerDossierModal rights split in two', () => {
    const foreman: StaffMember = { ...worker, id: 21, system_role: 'sub_admin' };

    it('gives the HR manager the bundles and not the panel switch', async () => {
        renderDossier({ worker: foreman, canAssignRoles: true, canGrantElite: false });

        await showTab('Права');

        expect(await screen.findByText('Права доступу')).toBeInTheDocument();
        expect(
            screen.queryByRole('switch', { name: /Доступ до Панелі керування/ }),
        ).not.toBeInTheDocument();
    });

    it('and the panel switch without the bundles to a viewer holding only the other', async () => {
        renderDossier({ worker: foreman, canAssignRoles: false, canGrantElite: true });

        await showTab('Права');

        expect(
            await screen.findByRole('switch', { name: /Доступ до Панелі керування/ }),
        ).toBeInTheDocument();
        expect(screen.queryByText('Права доступу')).not.toBeInTheDocument();
    });

    it('does not ask the server for the ladder it is not going to show', async () => {
        // GET /admin/roles moved to `assign_roles` in the same change, so the
        // request would come back 403 and put a red line on a working screen.
        renderDossier({ worker: foreman, canAssignRoles: false, canGrantElite: true });
        await showTab('Права');

        expect(
            await screen.findByRole('switch', { name: /Доступ до Панелі керування/ }),
        ).toBeInTheDocument();
        expect(staffApi.getSystemRoles).not.toHaveBeenCalled();
    });

    it('and does ask for it when the viewer may hand one out', async () => {
        renderDossier({ worker: foreman, canAssignRoles: true, canGrantElite: false });
        await showTab('Права');

        await waitFor(() => {
            expect(staffApi.getSystemRoles).toHaveBeenCalled();
        });
    });
});

/**
 * «Може відмічати себе» on a solderer's card — the owner, 27.08.2026.
 *
 * The switch decides whether somebody appears in the attendance list THEY are
 * looking at. A person on the «Працівник» bundle never looks at one, so on
 * their card it is a control with nothing behind it.
 */
describe('WorkerDossierModal self-marking switch', () => {
    const selfMark = () => screen.queryByRole('switch', { name: /Може відмічати себе/ });

    it('is not on a line worker card, next to the stealth switch that is', async () => {
        renderDossier({ canGrantElite: true });

        expect(await screen.findByRole('switch', { name: /Поза рейтингом/ })).toBeInTheDocument();
        expect(selfMark()).not.toBeInTheDocument();
    });

    it('stays on a foreman card, whose own row is exactly what it adds', async () => {
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canGrantElite: true,
        });

        expect(
            await screen.findByRole('switch', { name: /Може відмічати себе/ }),
        ).toBeInTheDocument();
    });

    /**
     * The second card it does not belong on, and this one decided by name.
     *
     * `f1b6d3e9c257` switched self-marking on for every rank at or above
     * «Старший», which swept HR in with the seniors and the director. The
     * owner drew the line on 28.08.2026: «кроме ейчар менеджер». Rank cannot
     * say it — HR sits between the foreman and the director, and both of those
     * do mark themselves — so the server refuses HR by code, and a switch left
     * drawn here would save and then do nothing.
     */
    it('is not on an HR card either, though the rank is above a foreman', async () => {
        renderDossier({
            worker: { ...worker, id: 22, system_role: 'hr' },
            canGrantElite: true,
        });

        expect(await screen.findByRole('switch', { name: /Поза рейтингом/ })).toBeInTheDocument();
        expect(selfMark()).not.toBeInTheDocument();
    });
});

/**
 * «Не можу свою власну роль поміняти на директора» — the owner, 19.08.2026.
 *
 * Two bundles at one rank hand out nothing and take nothing away when you move
 * between them; the server allows exactly that one sideways step on your own
 * profile and refuses every other. The dossier used to offer the whole ladder
 * and let the server answer with a flat «не можна».
 */
describe('WorkerDossierModal on the viewer own dossier', () => {
    const boss: StaffMember = {
        ...worker,
        id: 1,
        unique_code: 'D-001',
        system_role: 'super_admin',
    };

    /** The «Інші права…» picker — this screen carries several selects. */
    function roleSelect(current: string) {
        const found = screen
            .getAllByRole('combobox')
            .find((el) => (el as HTMLSelectElement).value === current);
        if (!found) throw new Error(`no role select showing «${current}»`);
        return found as HTMLSelectElement;
    }

    async function openOtherRights() {
        await showTab('Права');
        await userEvent.click(await screen.findByRole('button', { name: 'Інші права…' }));
    }

    it('offers only the roles of your own rank on your own profile', async () => {
        renderDossier({ worker: boss, canGrantElite: true, viewerCode: 'D-001' });
        await openOtherRights();

        const labels = within(roleSelect('super_admin'))
            .getAllByRole('option')
            .map((option) => option.textContent);
        expect(labels).toEqual(['Головний інженер', 'Керівник']);
        expect(
            screen.getByText(/собі можна призначити лише роль того самого рівня/),
        ).toBeInTheDocument();
    });

    /**
     * Changing your own role used to end the session, and the dialog said so.
     * The server now hands back a replacement cookie in the same response, so
     * the promise made here has to match: the panel refreshes itself.
     */
    it('promises a refresh rather than a re-login on your own profile', async () => {
        vi.mocked(adminApi.updateWorkerRole).mockResolvedValue({
            status: 'success',
            system_role: 'chief_engineer',
            session_refreshed: true,
            needs_password: false,
        });
        renderDossier({ worker: boss, canGrantElite: true, viewerCode: 'D-001' });
        await openOtherRights();

        await userEvent.selectOptions(roleSelect('super_admin'), 'chief_engineer');

        expect(
            await screen.findByText(/панель оновиться сама, виходити з акаунта не доведеться/),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Змінити роль' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerRole).toHaveBeenCalledWith(1, 'chief_engineer');
        });
    });

    /**
     * The curtain is the whole point of the change: without it the panels empty
     * out while the queries are re-read, which is what the owner saw and read as
     * lost data.
     */
    it('draws the curtain while the refreshed session settles', async () => {
        vi.mocked(adminApi.updateWorkerRole).mockResolvedValue({
            status: 'success',
            system_role: 'chief_engineer',
            session_refreshed: true,
            needs_password: false,
        });
        renderDossier({ worker: boss, canGrantElite: true, viewerCode: 'D-001' });
        await openOtherRights();
        await userEvent.selectOptions(roleSelect('super_admin'), 'chief_engineer');

        // From here the panel's own query never answers, so the curtain that
        // covers the re-read stays up long enough to be seen. In the plant it
        // is the network that takes those seconds.
        vi.mocked(staffApi.getSystemRoles).mockReturnValue(new Promise(() => undefined));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити роль' }));

        // By role, not by text: the curtain's accessible name is what a screen
        // reader announces, and the spinner beside it is deliberately hidden.
        expect(
            await screen.findByRole('alertdialog', { name: 'Оновлюємо ваші права…' }),
        ).toBeInTheDocument();
    });

    /**
     * The counterpart: somebody else's session really does die, so that dialog
     * must keep saying so.
     */
    it('still warns that somebody else has to sign in again', async () => {
        renderDossier({
            worker: { ...worker, system_role: 'sub_admin' },
            canGrantElite: true,
            viewerCode: 'D-001',
        });
        await openOtherRights();

        await userEvent.selectOptions(roleSelect('sub_admin'), 'worker');

        expect(
            await screen.findByText(/Активну сесію користувача буде завершено/),
        ).toBeInTheDocument();
    });

    // The narrowing is about whose dossier is open, not about who is looking:
    // the same «Керівник» editing somebody else still gets the whole ladder.
    it('leaves the full ladder on everybody else', async () => {
        renderDossier({
            worker: { ...worker, system_role: 'sub_admin' },
            canGrantElite: true,
            viewerCode: 'D-001',
        });
        await openOtherRights();

        const labels = within(roleSelect('sub_admin'))
            .getAllByRole('option')
            .map((option) => option.textContent);
        expect(labels).toEqual(['Головний інженер', 'Керівник', 'Бригадир', 'Працівник']);
    });
});

/**
 * Batch 10 gave stealth a reason, a deadline and an author, and added the
 * rating axis beside it. The reason is the only trace a hidden worker leaves
 * behind, so the field has to appear the moment a level is picked — before any
 * save — and travel with the save that follows.
 */
describe('WorkerDossierModal stealth paperwork', () => {
    const levelThree = 'Стелс 3 — повний стелс (табелі, рейтинг, розсилки, ТВ)';

    it('asks for a reason as soon as a level is picked', async () => {
        renderDossier({ canGrantElite: true });

        expect(screen.queryByLabelText(/Причина/)).not.toBeInTheDocument();
        await userEvent.selectOptions(await screen.findByDisplayValue('Видимий усім'), [
            screen.getByRole('option', { name: levelThree }),
        ]);

        expect(screen.getByLabelText(/Причина/)).toBeInTheDocument();
        expect(screen.getByLabelText(/Стелс до дати/)).toBeInTheDocument();
    });

    it('sends the reason and the deadline with the save', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ canGrantElite: true });

        await userEvent.selectOptions(await screen.findByDisplayValue('Видимий усім'), [
            screen.getByRole('option', { name: levelThree }),
        ]);
        await userEvent.type(screen.getByLabelText(/Причина/), 'Перевірка');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({
                    is_hidden: true,
                    stealth_reason: 'Перевірка',
                    // Explicitly null, never omitted: the key's presence is how
                    // the server tells "not sent" from "no deadline at all".
                    stealth_until: null,
                }),
            );
        });
    });

    it('leaves the paperwork out entirely when nobody is hidden', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ canGrantElite: true });

        await userEvent.click(await screen.findByRole('switch', { name: /Поза рейтингом/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerProfile).toHaveBeenCalled();
        });
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({ is_hidden_from_rating: true });
        // Omitted, not null: the server clears them itself once nothing hides
        // the person, and sending them back would re-assert a stale reason.
        expect(payload).not.toHaveProperty('stealth_reason');
        expect(payload).not.toHaveProperty('stealth_until');
    });

    it('«Може відмічати себе» is a switch, and an untouched one is not sent', async () => {
        // The flags' rule: an absent key means «не чіпати». A save that always
        // carried this one would re-assert it on every rates-only edit.
        //
        // On a foreman, because since 27.08.2026 the switch is not drawn at all
        // on the «Працівник» bundle — see «self-marking switch» above.
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canGrantElite: true,
        });

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'can_mark_self',
        );

        await userEvent.click(await screen.findByRole('switch', { name: /Може відмічати себе/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[1]?.[1]).toMatchObject({
                can_mark_self: true,
            });
        });
    });
});

describe('WorkerDossierModal override-all correction', () => {
    it('sends the mark to every foreman via override-day, not a single att row', async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValue({
            status: 'success',
            message: 'Явку перезаписано в усіх бригадирів (змін: 2)',
        });
        renderDossier();
        await showTab('Явка');

        await userEvent.click(
            await screen.findByRole('button', { name: 'Перезаписати явку в усіх бригадирів' }),
        );

        await waitFor(() => {
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, '2026-08-14', {
                is_present: true,
                hours: 9,
                minutes: 0,
                absence_reason: null,
            });
        });
    });
});

/**
 * «Не могу, пишет человеку нужен тг» — the owner, 19.08.2026.
 *
 * Appointing an HR manager used to 409 until the person's Telegram was linked,
 * and linking it meant proving yourself to the bot with a password a shop-floor
 * worker has never had. The promotion goes through now; what the dossier owes
 * the director is the other half of it — the password, once, on the spot.
 */
describe('WorkerDossierModal temporary password', () => {
    async function openOtherRights() {
        await showTab('Права');
        await userEvent.click(await screen.findByRole('button', { name: 'Інші права…' }));
    }

    function roleSelect(current: string) {
        const found = screen
            .getAllByRole('combobox')
            .find((el) => (el as HTMLSelectElement).value === current);
        if (!found) throw new Error(`no role select showing «${current}»`);
        return found as HTMLSelectElement;
    }

    it('warns that the promotion costs a session, and says who fixes the password', async () => {
        renderDossier({ canGrantElite: true });
        await openOtherRights();

        await userEvent.selectOptions(roleSelect('worker'), 'sub_admin');

        expect(await screen.findByText(/сама придумує пароль/)).toBeInTheDocument();
        expect(screen.getByText(/Telegram-бот/)).toBeInTheDocument();
    });

    it('closes on a promotion and says where the missing password comes from', async () => {
        // Until 28.08.2026 this stopped on a screen handing out six digits.
        // There is nothing left to do here — the person types a password of
        // their own at the login form — so the only thing owed is the sentence
        // that says so, or a director stands waiting for a step that is gone.
        vi.mocked(adminApi.updateWorkerRole).mockResolvedValue({
            status: 'success',
            system_role: 'sub_admin',
            session_refreshed: false,
            needs_password: true,
        });
        renderDossier({ canGrantElite: true });
        await openOtherRights();
        await userEvent.selectOptions(roleSelect('worker'), 'sub_admin');
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити роль' }));

        expect(
            await screen.findByText(/придумає собі пароль під час наступного входу/),
        ).toBeInTheDocument();
        expect(screen.queryByText(/тимчасовий пароль/i)).not.toBeInTheDocument();
    });

    it('offers a change that asks for the password the person still knows', async () => {
        renderDossier({ worker: { ...worker, system_role: 'sub_admin' }, canGrantElite: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('button', { name: /Змінити пароль/ }));

        await userEvent.type(screen.getByLabelText(/Поточний пароль/), 'старий-пароль');
        await userEvent.type(screen.getByLabelText('Новий пароль'), 'новий-пароль');
        await userEvent.type(screen.getByLabelText(/Повторіть новий пароль/), 'новий-пароль');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        await waitFor(() => {
            expect(adminApi.changeWorkerPassword).toHaveBeenCalledWith(
                7,
                'старий-пароль',
                'новий-пароль',
            );
        });
    });

    it('refuses to send a new password that was mistyped the second time', async () => {
        renderDossier({ worker: { ...worker, system_role: 'sub_admin' }, canGrantElite: true });
        await showTab('Права');
        await userEvent.click(await screen.findByRole('button', { name: /Змінити пароль/ }));

        await userEvent.type(screen.getByLabelText(/Поточний пароль/), 'старий-пароль');
        await userEvent.type(screen.getByLabelText('Новий пароль'), 'новий-пароль');
        await userEvent.type(screen.getByLabelText(/Повторіть новий пароль/), 'новий-паролю');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        expect(await screen.findByText('Нові паролі не збігаються')).toBeInTheDocument();
        expect(adminApi.changeWorkerPassword).not.toHaveBeenCalled();
    });

    it('keeps the reset behind a confirmation naming what it costs', async () => {
        renderDossier({ worker: { ...worker, system_role: 'sub_admin' }, canGrantElite: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('button', { name: /Скинути пароль/ }));

        expect(await screen.findByText(/разом з усіма активними сесіями/)).toBeInTheDocument();
        // The confirm names both halves of what it costs, so it reads
        // differently from the button that opened it — and so a mis-scoped
        // query here cannot pass by clicking the trigger a second time.
        await userEvent.click(screen.getByRole('button', { name: 'Скинути й завершити сесії' }));

        await waitFor(() => {
            expect(adminApi.resetWorkerPassword).toHaveBeenCalledWith(7);
        });
    });

    it('offers nothing to a worker who signs in by scanning a QR code', async () => {
        renderDossier({ canGrantElite: true });
        await showTab('Права');

        await screen.findByText('Права: за посадою — Працівник');
        expect(screen.queryByRole('button', { name: /Змінити пароль/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути пароль/ })).not.toBeInTheDocument();
    });
});

/**
 * The owner, 20.08.2026: «или удалить человека полностью, или в архив».
 *
 * The two are not severities of one action. What separates them is the payroll
 * number — reserved forever, or handed to the next new hire — so each
 * confirmation says which, and the test asserts on that sentence rather than
 * on the button alone.
 */
describe('WorkerDossierModal taking somebody off the roster', () => {
    const founder = { ...worker, id: 1, system_role: 'super_admin' };

    beforeEach(() => {
        vi.mocked(foremanApi.deleteWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'archive', full_name: 'Тестовий Працівник', unique_code: '007' },
        });
    });

    it('archives with the number kept, and says so before it happens', async () => {
        renderDossier({ canGrantElite: true });

        await userEvent.click(await screen.findByRole('button', { name: /В архів/ }));

        expect(
            await screen.findByText(/лишається закріпленим за ним назавжди/),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Перевести в архів' }));

        await waitFor(() => {
            expect(foremanApi.deleteWorker).toHaveBeenCalledWith(7, 'archive');
        });
    });

    it('deletes with the number freed, and says that instead', async () => {
        vi.mocked(foremanApi.deleteWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'delete', full_name: 'Тестовий Працівник', unique_code: '007' },
        });
        renderDossier({ canGrantElite: true });

        await userEvent.click(await screen.findByRole('button', { name: 'Видалити' }));

        // The number and its fate, both in the sentence the director reads.
        expect(await screen.findByText(/007 звільниться/)).toBeInTheDocument();
        expect(screen.getByText(/оберіть «В архів»/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Видалити назавжди' }));

        await waitFor(() => {
            expect(foremanApi.deleteWorker).toHaveBeenCalledWith(7, 'delete');
        });
    });

    it('sends nothing when the confirmation is dismissed', async () => {
        renderDossier({ canGrantElite: true });

        await userEvent.click(await screen.findByRole('button', { name: /В архів/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(foremanApi.deleteWorker).not.toHaveBeenCalled();
    });

    it('offers neither for the very first account', async () => {
        renderDossier({ worker: founder, canGrantElite: true });

        // The delete button turns into «Творець»; the archive one is disabled
        // beside it, because the founder must not vanish by the softer door.
        expect(await screen.findByRole('button', { name: 'Творець' })).toBeDisabled();
        expect(screen.getByRole('button', { name: /В архів/ })).toBeDisabled();
    });

    it('draws neither button for a viewer with neither right', async () => {
        // They used to be drawn for anybody who could open the dossier and
        // tease a 403 — the owner's «дыры в безопасности» list, 28.08.2026.
        renderDossier({ canGrantElite: true, canArchive: false, canDelete: false });

        expect(await screen.findByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /В архів/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Видалити' })).not.toBeInTheDocument();
    });

    it('draws «В архів» without «Видалити» for archive_workers alone', async () => {
        // Batch «Г5»: the two rights split so HR archives leavers without
        // holding the door that frees a payroll number. Each button now reads
        // its own right.
        renderDossier({ canGrantElite: true, canArchive: true, canDelete: false });

        expect(await screen.findByRole('button', { name: /В архів/ })).toBeEnabled();
        expect(screen.queryByRole('button', { name: 'Видалити' })).not.toBeInTheDocument();
    });
});

describe('WorkerDossierModal personal finances', () => {
    it('offers no rate inputs, not even to «Керівник»', () => {
        // «Персональні фінанси (грн)» took four numbers per person on three
        // screens and priced nothing: payroll pays by post, and the one live
        // value in the plant was a monthly salary typed into an hourly field.
        // Removed 26.08.2026 (audit M-6); the columns stay in the database so
        // a piece-rate feature can be designed on purpose rather than
        // inherited from inputs nobody knew were dead.
        renderDossier({ viewerRole: 'super_admin' });

        expect(screen.queryByText('Персональні фінанси (грн)')).not.toBeInTheDocument();
    });
});

/**
 * Correcting somebody else's day is `override_attendance`, not a consequence
 * of being able to read the calendar.
 *
 * «Скинути явку» deletes every mark a person has for a date and leaves a
 * tombstone so no panel can put one back — and it sat behind VIEW_ALL_LOGS,
 * which every foreman holds. The server refuses it now; drawing the button
 * anyway would only produce «Недостатньо прав» on a screen that offered it.
 */
describe('WorkerDossierModal attendance corrections', () => {
    it('offers both controls to whoever may use them', async () => {
        renderDossier({ canOverrideAttendance: true });
        await showTab('Явка');

        expect(await screen.findByRole('button', { name: /Скинути явку/ })).toBeInTheDocument();
        expect(screen.getByText('Корекція явки (всі бригадири)')).toBeInTheDocument();
    });

    it('offers neither without the right', async () => {
        renderDossier({ canOverrideAttendance: false });
        await showTab('Явка');

        // The dossier itself still opens, and the marks are still readable —
        // that is the read right, and taking it away would blind the foreman.
        expect(await screen.findByText('Історія відміток (Сьогодні)')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути явку/ })).not.toBeInTheDocument();
        expect(screen.queryByText('Корекція явки (всі бригадири)')).not.toBeInTheDocument();
    });
});

/**
 * «нужно досье на вкладки поделить что бы было все интуитивно понятно» — the
 * owner, 25.08.2026.
 *
 * The dossier was one column: to correct somebody's day a director scrolled
 * past the pay rates and the stealth paperwork to reach it. The three tabs are
 * the ones «Люди» already opens with, so the two frames read alike.
 */
describe('WorkerDossierModal tabs', () => {
    it('opens on «Дані», with the marks a click away rather than below', async () => {
        renderDossier();

        expect(await screen.findByRole('tab', { name: 'Дані' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        expect(screen.queryByText('Історія відміток (Сьогодні)')).not.toBeInTheDocument();

        await showTab('Явка');
        expect(await screen.findByText('Історія відміток (Сьогодні)')).toBeInTheDocument();
    });

    it('offers no «Права» tab to a viewer who cannot hand any out', () => {
        renderDossier({ canGrantElite: false });

        expect(screen.getByRole('tab', { name: 'Дані' })).toBeInTheDocument();
        expect(screen.queryByRole('tab', { name: 'Права' })).not.toBeInTheDocument();
    });

    it('falls back to «Дані» when the remembered tab is one this viewer cannot see', async () => {
        // A director's own browser, opened next by a foreman standing at it.
        window.localStorage.setItem('director_dossier_tab', JSON.stringify('rights'));
        renderDossier({ canGrantElite: false });

        expect(await screen.findByRole('tab', { name: 'Дані' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        expect(screen.getByLabelText('ID-код')).toBeInTheDocument();
    });
});

/**
 * «почему сейчас в панели директора нету номера телефона человека и почта» —
 * the owner, 25.08.2026.
 *
 * The data was never missing: /admin/leaderboard keeps personal contacts out of
 * the roster on purpose, and until now only the HR manager's own card asked the
 * endpoint for them. The dossier asks too — behind the same right.
 */
describe('WorkerDossierModal contacts', () => {
    it('shows what the server holds, once it answers', async () => {
        vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
            phone: '+380671112233',
            email: 'ivan@example.com',
        });
        renderDossier({ canEditContacts: true });

        expect(await screen.findByDisplayValue('+380671112233')).toBeInTheDocument();
        expect(screen.getByDisplayValue('ivan@example.com')).toBeInTheDocument();
    });

    it('draws nothing, and asks for nothing, without register_workers', async () => {
        renderDossier({ canEditContacts: false });

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Телефон')).not.toBeInTheDocument();
        expect(adminApi.getWorkerContacts).not.toHaveBeenCalled();
    });

    it('leaves untouched contacts out of the save, so a rates edit cannot erase a phone', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
            phone: '+380671112233',
            email: null,
        });
        renderDossier({ canEditContacts: true });

        await screen.findByDisplayValue('+380671112233');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).not.toHaveProperty('phone');
        expect(payload).not.toHaveProperty('email');
    });

    it('sends an emptied phone as null, which is how the server is told to erase it', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
            phone: '+380671112233',
            email: null,
        });
        renderDossier({ canEditContacts: true });

        await userEvent.clear(await screen.findByDisplayValue('+380671112233'));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({ phone: null });
        // The one the director did not touch stays absent all the same.
        expect(payload).not.toHaveProperty('email');
    });

    it('sends a new number, and only it', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ canEditContacts: true });

        // Enabled, not merely present: the field is disabled until the GET
        // answers, and typing into a disabled input does nothing at all.
        const phone = await screen.findByLabelText('Телефон');
        await waitFor(() => expect(phone).toBeEnabled());
        await userEvent.type(phone, '+380990001122');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({ phone: '+380990001122' });
        expect(payload).not.toHaveProperty('email');
    });

    it('sends neither while the contacts are still on their way', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        // Never answers: the two fields are empty because nothing is known yet,
        // not because anybody cleared them.
        vi.mocked(adminApi.getWorkerContacts).mockReturnValue(new Promise(() => undefined));
        renderDossier({ canEditContacts: true });

        expect(await screen.findByLabelText('Телефон')).toBeDisabled();
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).not.toHaveProperty('phone');
        expect(payload).not.toHaveProperty('email');
    });
});

/**
 * The face at the top of «Дані».
 *
 * Behind `register_workers`, like the contacts beneath it: the routes are, and
 * a control that is absent before the click beats a 403 after it.
 */
describe('WorkerDossierModal photograph', () => {
    const aPhotograph = () => new File([new Uint8Array(8)], 'face.png', { type: 'image/png' });
    const face = () => document.body.querySelector('img');

    it('is not drawn at all for a viewer who may not change it', async () => {
        renderDossier({ canEditContacts: false });

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Фото працівника')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /фото/i })).not.toBeInTheDocument();
    });

    it('shows the stored photograph at the version the roster carries', async () => {
        renderDossier({
            canEditContacts: true,
            worker: { ...worker, photo_version: 5 },
        });

        await screen.findByLabelText('ID-код');
        expect(face()).toHaveAttribute('src', '/api/v1/workers/7/photo?size=full&v=5');
    });

    it('stores a chosen photograph at once, without waiting for «Зберегти»', async () => {
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValue({
            version: 6,
            bg_removed: true,
            crop: { x: 0, y: 0, size: 100 },
        });
        renderDossier({
            canEditContacts: true,
            worker: { ...worker, photo_version: 5 },
        });
        await screen.findByLabelText('ID-код');

        await userEvent.upload(screen.getByLabelText('Фото працівника'), aPhotograph());

        await waitFor(() =>
            expect(adminApi.uploadWorkerPhoto).toHaveBeenCalledWith(7, expect.any(File)),
        );
        // A photograph has nothing to do with the payroll number beside it, and
        // closing the dossier unsaved must not throw a face away.
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
        await waitFor(() =>
            expect(face()).toHaveAttribute('src', '/api/v1/workers/7/photo?size=full&v=6'),
        );
    });

    it('asks before taking one off, and puts the initials back afterwards', async () => {
        renderDossier({
            canEditContacts: true,
            worker: { ...worker, photo_version: 5 },
        });
        await screen.findByLabelText('ID-код');

        await userEvent.click(screen.getByRole('button', { name: /Видалити фото/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Так, видалити' }));

        await waitFor(() => expect(adminApi.deleteWorkerPhoto).toHaveBeenCalledWith(7));
        await waitFor(() => expect(face()).toBeNull());
        expect(screen.getByText('ТП')).toBeInTheDocument();
    });

    it('offers nothing to delete when there is no photograph', async () => {
        renderDossier({ canEditContacts: true });

        await screen.findByLabelText('ID-код');
        expect(screen.queryByRole('button', { name: /Видалити фото/ })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Додати фото/ })).toBeInTheDocument();
    });

    it('says a refused upload out loud instead of showing a face that is not there', async () => {
        vi.mocked(adminApi.uploadWorkerPhoto).mockRejectedValue(
            new Error('Файл завеликий — оберіть фото до 10 МБ'),
        );
        renderDossier({ canEditContacts: true });
        await screen.findByLabelText('ID-код');

        await userEvent.upload(screen.getByLabelText('Фото працівника'), aPhotograph());

        expect(await screen.findByText(/Файл завеликий/)).toBeInTheDocument();
        expect(face()).toBeNull();
    });
});
