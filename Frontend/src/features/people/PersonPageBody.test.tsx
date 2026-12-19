import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PersonPageBody from './PersonPageBody';
import { adminApi, type StaffMember, type WorkerRights } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi, type SystemRolesPayload } from '@/api/staff.api';
import { PanelDayContext } from '@/features/panel/panelDay';
import { formatFullDate, todayLocalISO } from '@/lib/date';
import { enterDay, lendShowPicker, typedDay } from '@/test/dateField';

// The module's own exports stay: `dayExportedFrom` reads a «Х-9» refusal.
vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            getAttendanceHistory: vi.fn(),
            overrideDayAttendance: vi.fn(),
            resetWorkerAttendance: vi.fn(),
        },
    };
});
vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerRights: vi.fn(),
        setWorkerPermission: vi.fn(),
        // «Повернути права посади» on «Права» («К-N6»).
        applyPostBaseRights: vi.fn(),
        updateWorkerProfile: vi.fn(),
        changeWorkerPassword: vi.fn(),
        resetWorkerPassword: vi.fn(),
        getWorkerContacts: vi.fn(),
        uploadWorkerPhoto: vi.fn(),
        deleteWorkerPhoto: vi.fn(),
        // The table-PIN block, drawn for a reader with canEditContacts.
        getWorkerStationPin: vi.fn(),
        getWorkerBadge: vi.fn(),
        setWorkerStationPin: vi.fn(),
        // «Скасувати останню зміну» («Ж-9», P-154 B3).
        undoEmploymentChange: vi.fn(),
    },
}));
// The module's own exports are kept: `postOptions` — the shared rule that
// decides which posts this reader may hand out — lives beside the client here,
// and a factory that replaced the whole module would leave the dossier calling
// undefined.
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            getSystemRoles: vi.fn(),
        },
    };
});
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { archiveWorker: vi.fn() },
}));

const worker: StaffMember = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: '007',
    specialization: 'solderer',
    system_role: 'worker',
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
        canManageSystem?: boolean;
        canAssignRoles?: boolean;
        canEditContacts?: boolean;
        canSetTableSignIn?: boolean;
        canOverrideAttendance?: boolean;
        canSeePay?: boolean;
        canViewProduction?: boolean;
        canReadJournal?: boolean;
        canArchive?: boolean;
        viewerRole?: string;
        /** Set to the subject's own code to render their own dossier. */
        viewerCode?: string | null;
        liveAttendance?: LiveAttendanceRow[];
        /** Field tags from «До заповнення», ringed on «Дані». */
        highlightFields?: string[];
        /** The panel's day («Р-27m»); today when absent. */
        attDate?: string;
        /** The day the marks were read for; the panel's day when absent. */
        attendanceDay?: string;
    } = {},
) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    // Today is the module's TODAY, held by the panel's context: the card's
    // «сьогодні» never reads the wall clock again at render, so a run across
    // midnight cannot split the two (run 426 died on that class of test).
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <PanelDayContext.Provider
                value={{ day: TODAY, today: TODAY, isToday: true, setDay: vi.fn() }}
            >
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </PanelDayContext.Provider>
        </QueryClientProvider>
    );
    const element = (next: typeof overrides) => (
        <PersonPageBody
            worker={next.worker ?? worker}
            canManageSystem={next.canManageSystem ?? false}
            canAssignRoles={next.canAssignRoles ?? next.canManageSystem ?? false}
            canEditContacts={next.canEditContacts ?? false}
            canSetTableSignIn={next.canSetTableSignIn ?? next.canEditContacts ?? false}
            canOverrideAttendance={next.canOverrideAttendance ?? true}
            canSeePay={next.canSeePay ?? false}
            canViewProduction={next.canViewProduction ?? false}
            canArchive={next.canArchive ?? true}
            viewerCode={next.viewerCode ?? null}
            viewerRole={next.viewerRole ?? 'super_admin'}
            canReadJournal={next.canReadJournal ?? false}
            onClosed={onClosed}
            loadData={loadData}
            liveAttendance={next.liveAttendance ?? liveAttendance}
            attDate={next.attDate ?? TODAY}
            {...(next.attendanceDay !== undefined ? { attendanceDay: next.attendanceDay } : {})}
            {...(next.highlightFields ? { highlightFields: next.highlightFields } : {})}
        />
    );
    const onClosed = vi.fn();
    const loadData = vi.fn();
    const result = render(element(overrides), { wrapper });
    /** The same card with some props moved, as the panel's day moves them. */
    const moveTo = (next: typeof overrides) => result.rerender(element({ ...overrides, ...next }));
    return { ...result, moveTo };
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

/**
 * Types a new «ID-код». «Зберегти» waits for a change (owner, 13.11.2026), so a
 * test about what a save leaves OUT changes this one field to have a save.
 */
async function changeCode(code: string) {
    const field = await screen.findByLabelText('ID-код');
    await userEvent.clear(field);
    await userEvent.type(field, code);
}

/** One named «набір прав» as GET /admin/roles ships it — post bundles never do. */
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
        // Never a post's own bundle: this route filters those out, and the
        // dossier is the caller that must not ask for them.
        is_post_base: false,
        locked_permissions: [],
        holders: 0,
        posts: 0,
        permissions: [],
        ...over,
    };
}

/**
 * The named bundles as the server sends them. Since D1 the dossier reads this
 * only to place the viewer on the rank ladder and to name a bundle worn on
 * top of a post — the matrix on «Права» has its own payload below.
 */
const SERVER_ROLES: SystemRolesPayload = {
    status: 'success',
    data: [
        bundle({
            role: 'super_admin',
            label: 'Директор',
            rank: 6,
            display_order: 20,
            is_management: true,
            long_session: true,
            permissions: [{ code: 'access_control_panel', label: 'Доступ до панелі' }],
        }),
        bundle({
            role: 'shift_lead',
            label: 'Керівник зміни',
            rank: 5,
            display_order: 35,
            is_management: true,
            long_session: true,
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

/** The rights payload as GET /admin/worker/{id}/permissions answers it. */
function rights(over: Partial<WorkerRights> = {}): WorkerRights {
    return {
        worker_id: 7,
        full_name: 'Тестовий Працівник',
        role_label: 'Паяльщик',
        long_session: false,
        base: [],
        granted: [],
        revoked: [],
        effective: [],
        locked: [],
        editable: true,
        refusal: null,
        all_permissions: [
            { code: 'access_control_panel', label: 'Доступ до панелі керування' },
            { code: 'print_labels', label: 'Друкує етикетки' },
        ],
        viewer_permissions: ['access_control_panel', 'print_labels', 'manage_system'],
        ...over,
    };
}

/** The card on today: the fixture marks are today's («Р-27m» names any other day). */
const TODAY = todayLocalISO();
const TODAY_WORDS = formatFullDate(TODAY);

beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({ phone: null, email: null });
    vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValue({
        version: 1,
        bg_removed: true,
        crop: { x: 0, y: 0, size: 100 },
    });
    vi.mocked(adminApi.deleteWorkerPhoto).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.getSystemRoles).mockResolvedValue(SERVER_ROLES);
    vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights());
    vi.mocked(directorApi.getAttendanceHistory).mockResolvedValue([]);
    vi.mocked(adminApi.getWorkerStationPin).mockResolvedValue({
        is_set: false,
        set_at: null,
        editable: true,
    });
    vi.mocked(adminApi.getWorkerBadge).mockResolvedValue({
        issued: false,
        issued_at: null,
        issued_by_name: null,
        editable: true,
    });
});

describe('the person page change log', () => {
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
        expect(await screen.findByText('Відмітки за сьогодні')).toBeInTheDocument();
        expect(screen.queryByText('Історія змін явки')).not.toBeInTheDocument();
    });
});

/**
 * «Що означає тут директор (не активна)?» — the owner, batch 10.
 *
 * The suffix was computed, not stored: any post missing from «Довідник посад»
 * got it. Two unrelated situations shared the wording — a post the director
 * retired, and a code the dictionary refuses to hold at all — and both read as
 * a broken row.
 *
 * The subject here is `super_admin` rather than `director`, which was the
 * owner's own example: «Ж-1b» put «Директор» into the dictionary as an ordinary
 * post, and what is left refused are the three codes that are also BUNDLE
 * codes. Both still read «Директор» on screen, which is the point of the
 * refusal — one name, two meanings, and only one of them assignable.
 */
describe('the person page post field', () => {
    it('names a management code as one, and refuses to hand it out', async () => {
        renderDossier({ worker: { ...worker, specialization: 'super_admin' } });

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
 * Since «Ж-1b» «Довідник посад» carries «Директор» and «Керівник зміни», and a
 * post hands out a bundle of its own — so two rows of an ordinary dropdown are
 * now a promotion to rank 6 and rank 5. The server refuses a grant the actor
 * may not make (`services/admin_authority.role_grant_refusal`); what the
 * dossier owes is saying so BEFORE the form is filled in, the same debt the
 * rights matrix pays by greying a switch instead of answering 403.
 */
describe('the person page post field and the grant ladder', () => {
    /** The dictionary as it reads after the migration: two posts with rank. */
    const ORG_CHART = [
        { value: 'solderer', label: 'Паяльщик', default_role_code: 'post_1', default_role_rank: 0 },
        { value: 'director', label: 'Директор', default_role_code: 'post_2', default_role_rank: 6 },
        {
            value: 'shift_supervisor',
            label: 'Керівник зміни',
            default_role_code: 'post_3',
            default_role_rank: 5,
        },
    ];

    /**
     * The dictionary answer as one reader gets it. The rank rides in THIS
     * payload and not in GET /admin/roles on purpose, and the fixtures below
     * are the reason: that route is behind `assign_roles`, which nobody who
     * needs the greying holds. A test that fed the rank from there had to
     * invent a foreman who may assign bundles — a person the plant cannot
     * produce — and passed while the screen stayed broken for the two readers
     * it was written for.
     */
    const directoryFor = (viewerRank?: number) => ({
        posts: ORG_CHART,
        ...(viewerRank === undefined ? {} : { viewerRank }),
    });

    it('offers both management posts to a director, who may grant his own rank', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue(directoryFor(6));
        renderDossier({ canAssignRoles: true });

        expect(await screen.findByRole('option', { name: 'Директор' })).toBeEnabled();
        expect(screen.getByRole('option', { name: 'Керівник зміни' })).toBeEnabled();
    });

    it('greys what a «Керівник зміни» may not hand out, and says why', async () => {
        // The reader this exists for, exactly as the plant produces him: the
        // panel is his (`access_control_panel`), the bundle list is not
        // (`assign_roles`), so `canAssignRoles` is false and GET /admin/roles
        // is never requested. His own post goes too — rank 5 may grant only
        // strictly below itself — which is the ladder, not an oversight.
        vi.mocked(staffApi.getSpecializations).mockResolvedValue(directoryFor(5));
        renderDossier({ canAssignRoles: false, viewerRole: 'shift_lead' });

        expect(
            await screen.findByRole('option', { name: 'Директор (вище за ваші права)' }),
        ).toBeDisabled();
        expect(
            screen.getByRole('option', { name: 'Керівник зміни (вище за ваші права)' }),
        ).toBeDisabled();
        // The trade he moves people between every week is untouched.
        expect(screen.getByRole('option', { name: 'Паяльщик' })).toBeEnabled();
    });

    it('greys them for a foreman handed the panel by name', async () => {
        // The second reader: rank 3, no `assign_roles`, and the panel granted
        // to him personally rather than through his bundle.
        vi.mocked(staffApi.getSpecializations).mockResolvedValue(directoryFor(3));
        renderDossier({ canAssignRoles: false, viewerRole: 'sub_admin' });

        expect(
            await screen.findByRole('option', { name: 'Директор (вище за ваші права)' }),
        ).toBeDisabled();
        expect(screen.getByRole('option', { name: 'Паяльщик' })).toBeEnabled();
    });

    it('decides nothing when the server sent no rank', async () => {
        // An older backend, or a payload that lost the field: unknown must mean
        // «leave the list alone» — the server is still the authority — and
        // never «grey out every post», which is what a rank defaulted to 0
        // would produce for a director who wears a post bundle.
        vi.mocked(staffApi.getSpecializations).mockResolvedValue(directoryFor(undefined));
        renderDossier({ canAssignRoles: false });

        expect(await screen.findByRole('option', { name: 'Директор' })).toBeEnabled();
        expect(screen.getByRole('option', { name: 'Керівник зміни' })).toBeEnabled();
    });
});

/**
 * Since D1 the post carries the base rights, so moving somebody to another
 * post is a rights event: the server wipes the personal checkboxes and ends
 * the person's sessions («Сбрасываются на базовые» — the owner, 29.08.2026).
 * What the dossier owes is the question BEFORE the save — after it there is
 * nothing left to decline.
 */
describe('the person page post change resets rights', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльщик' },
                { value: 'welder', label: 'Зварювальник' },
            ],
        });
    });

    async function pickWelder() {
        // Wait for the dictionary: until it lands the current post renders
        // through the disabled fallback option and there is nothing to pick.
        const select = await screen.findByDisplayValue('Паяльщик');
        await userEvent.selectOptions(select, 'welder');
    }

    it('asks before the save, and a refusal sends nothing', async () => {
        renderDossier();
        await pickWelder();

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText('Змінити посаду?')).toBeInTheDocument();
        expect(screen.getByText(/Тестовий Працівник: Паяльщик → Зварник\./)).toBeInTheDocument();
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();

        await userEvent.click(screen.getByRole('button', { name: 'Скасувати' }));
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
    });

    it('applies the post’s rights on the default answer, and reports the wipe', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: {
                rights_reset: {
                    old_role: 'post_1',
                    new_role: 'post_2',
                    new_role_label: 'Зварювальник',
                    removed_overrides: 2,
                    kept_overrides: 0,
                },
            },
        });
        renderDossier();
        await pickWelder();

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        await userEvent.click(
            await screen.findByRole('button', { name: 'Застосувати права посади' }),
        );

        await waitFor(() => {
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ specialization: 'welder' }),
            );
        });
        // The default answer is the absence of the key — what every older
        // client sends — never an explicit false.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'keep_overrides',
        );
        expect(
            await screen.findByText('Застосовано права посади: Зварювальник, знято винятків: 2'),
        ).toBeInTheDocument();
    });

    /**
     * «К-N6» (owner, 11.09.2026): the question names every exception that
     * would go — read fresh from the rights payload, labels and all — and
     * keeping them is the answer beside the default.
     */
    it('names each right that would go, and keeps them on the second answer', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({ granted: ['access_control_panel'], revoked: ['print_labels'] }),
        );
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: {
                rights_reset: {
                    old_role: 'post_1',
                    new_role: 'post_2',
                    new_role_label: 'Зварювальник',
                    removed_overrides: 0,
                    kept_overrides: 2,
                },
            },
        });
        renderDossier({ canManageSystem: true });
        await pickWelder();

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        const list = await screen.findByRole('list', { name: 'Персональні винятки' });
        expect(list).toHaveTextContent('Доступ до панелі керування');
        expect(list).toHaveTextContent('змінено вручну');
        expect(list).toHaveTextContent('Друкує етикетки');
        expect(list).toHaveTextContent('знято вручну');
        expect(screen.getByText('Персональні винятки, які зникнуть (2):')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Залишити персональні винятки' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(
                7,
                expect.objectContaining({ specialization: 'welder', keep_overrides: true }),
            );
        });
        expect(
            await screen.findByText('Посада змінена: персональні винятки збережено (2)'),
        ).toBeInTheDocument();
    });

    it('warns about your own session when the dossier is your own', async () => {
        renderDossier({ viewerCode: '007' });
        await pickWelder();

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(/Це ваш власний профіль - ваша сесія завершиться/),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Скасувати' }));
        expect(adminApi.updateWorkerProfile).not.toHaveBeenCalled();
    });
});

/**
 * «Повернути права посади» («К-N6»): once a post change may keep the personal
 * exceptions, «Права» needs a way to drop them later — one request, asked
 * first, because once the arrays are empty nobody can say which rights were
 * the person's own.
 */
describe('the person page gives the post’s rights back', () => {
    it('is not offered when there is nothing to give back', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights({ has_custom_rights: false }));
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(await screen.findByText('База:')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Повернути права посади' }),
        ).not.toBeInTheDocument();
    });

    it('is not offered to a viewer the server does not let edit this person', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                granted: ['access_control_panel'],
                has_custom_rights: true,
                editable: false,
                refusal:
                    'Недостатньо прав: не можна редагувати права рівного або вищого за посадою',
            }),
        );
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(await screen.findByText(/Недостатньо прав/)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Повернути права посади' }),
        ).not.toBeInTheDocument();
    });

    it('names what goes, then drops it in one request', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                granted: ['access_control_panel'],
                effective: ['access_control_panel'],
                has_custom_rights: true,
            }),
        );
        vi.mocked(adminApi.applyPostBaseRights).mockResolvedValue({
            status: 'success',
            data: { changed: true, removed_overrides: 1, sessions_ended: 1 },
        });
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(
            await screen.findByRole('button', { name: 'Повернути права посади' }),
        );

        expect(await screen.findByText('Повернути права посади?')).toBeInTheDocument();
        expect(
            screen.getByText(
                /Персональні винятки, які зникнуть \(1\): Доступ до панелі керування\./,
            ),
        ).toBeInTheDocument();
        expect(adminApi.applyPostBaseRights).not.toHaveBeenCalled();

        // The confirm's own button is portalled after the tab's, so it is last.
        const buttons = screen.getAllByRole('button', { name: 'Повернути права посади' });
        await userEvent.click(buttons.at(-1)!);

        await waitFor(() => expect(adminApi.applyPostBaseRights).toHaveBeenCalledWith(7));
        expect(
            await screen.findByText(
                'Застосовано права посади, знято винятків: 1. Активних сесій завершено: 1',
            ),
        ).toBeInTheDocument();
    });

    /**
     * The «К-N8» review's own person: the deviation IS the bundle. Not one
     * checkbox on his matrix is marked, so a sentence about marks describes
     * nothing he can see — both sentences name the move instead, and the
     * logout warning comes from the server, which is the side that knows a
     * bundle move ends sessions with both arrays empty.
     */
    it('names the bundle a person leaves when no checkbox is marked', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                role_label: 'Бригадир',
                has_custom_rights: true,
                post_base: { label: 'Паяльщик', moves_bundle: true, ends_sessions: true },
            }),
        );
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(
            await screen.findByText(
                'Переводить людину з набору «Бригадир» на базу посади «Паяльщик».',
            ),
        ).toBeInTheDocument();

        await userEvent.click(
            await screen.findByRole('button', { name: 'Повернути права посади' }),
        );

        expect(await screen.findByText('Повернути права посади?')).toBeInTheDocument();
        expect(
            screen.getByText(
                /Людина перейде з набору «Бригадир» на базу посади «Паяльщик»\. Активні сесії/,
            ),
        ).toBeInTheDocument();
    });

    /**
     * «Л-0» (12.09.2026): the one row the press can ruin. The foreman's post
     * has no row in «Довідник посад», so «the post's base» is «Працівник» by
     * fallback, and the press would take the plant from him and end his
     * password login. The dialog says why, names every right, and names the
     * password — instead of a move between two bundles that read as
     * «Бригадир» → «Бригадир».
     */
    it('names what a foreman would lose, the password with it, and why', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                role_label: 'Бригадир',
                has_custom_rights: true,
                post_base: {
                    label: 'Працівник',
                    post_label: 'Бригадир',
                    post_in_dictionary: false,
                    moves_bundle: true,
                    ends_sessions: true,
                    losing: [
                        { code: 'view_all_logs', label_uk: 'Бачить явку і виробіток усіх' },
                        { code: 'register_workers', label_uk: 'Реєструє працівників' },
                    ],
                    loses_password_login: true,
                },
            }),
        );
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(
            await screen.findByRole('button', { name: 'Повернути права посади' }),
        );

        expect(await screen.findByText('Повернути права посади?')).toBeInTheDocument();
        const message = screen.getByText(/не має рядка в «Довіднику посад»/);
        expect(message).toHaveTextContent(
            'Посада «Бригадир» не має рядка в «Довіднику посад», тому правами посади є ' +
                'набір «Працівник». Спочатку оберіть посаду з довідника, якщо це не те, що ' +
                'ви хочете.',
        );
        expect(message).toHaveTextContent(
            'Людина перейде на набір «Працівник» і втратить: Бачить явку і виробіток усіх, ' +
                'Реєструє працівників.',
        );
        expect(message).toHaveTextContent('Вхід за паролем припиниться - далі лише QR.');
        expect(message).toHaveTextContent('Активні сесії людини буде завершено');
        expect(adminApi.applyPostBaseRights).not.toHaveBeenCalled();
    });
});

/**
 * «в досье огромнейший список прав, поиск, галочки» — the owner, 29.08.2026.
 *
 * The «Права» tab is the matrix: the post's base plus personal checkboxes,
 * one PUT per cell. Every rule arrives as data (`editable`, `locked`,
 * `viewer_permissions`), so a checkbox the server would refuse is grey with
 * its reason under it instead of answering 403 after the click.
 */
describe('the person page rights matrix', () => {
    const access = () => screen.getByRole('switch', { name: /Доступ до панелі керування/ });

    it('names the post as the base and sends one grant through its own PUT', async () => {
        vi.mocked(adminApi.setWorkerPermission).mockResolvedValue({
            status: 'success',
            data: {
                changed: true,
                sessions_ended: 0,
                granted: ['access_control_panel'],
                revoked: [],
                effective: ['access_control_panel'],
            },
        });
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(await screen.findByText('База:')).toBeInTheDocument();
        expect(screen.getByText('Паяльщик')).toBeInTheDocument();
        expect(access()).not.toBeChecked();

        await userEvent.click(access());

        await waitFor(() => {
            expect(adminApi.setWorkerPermission).toHaveBeenCalledWith(
                7,
                'access_control_panel',
                true,
            );
        });
        // One toast for the burst since 11.09.2026, said once the matrix has
        // been still for the quiet period — a burst of one included.
        expect(
            await screen.findByText('Права оновлено: 1', {}, { timeout: 3000 }),
        ).toBeInTheDocument();
        // Settled on the arrays the PUT answered with, not on a refetch — and
        // a deviation from the base is labelled as one.
        await waitFor(() => expect(access()).toBeChecked());
        expect(screen.getByText('змінено вручну')).toBeInTheDocument();
    });

    it('taking a right away names the sessions it ended', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({ base: ['access_control_panel'], effective: ['access_control_panel'] }),
        );
        vi.mocked(adminApi.setWorkerPermission).mockResolvedValue({
            status: 'success',
            data: {
                changed: true,
                sessions_ended: 2,
                granted: [],
                revoked: ['access_control_panel'],
                effective: [],
            },
        });
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('switch', { name: /Доступ до панелі/ }));

        await waitFor(() => {
            expect(adminApi.setWorkerPermission).toHaveBeenCalledWith(
                7,
                'access_control_panel',
                false,
            );
        });
        // The one side effect nobody at the screen can see still rides along.
        expect(
            await screen.findByText(
                'Права оновлено: 1. Активних сесій завершено: 2',
                {},
                { timeout: 3000 },
            ),
        ).toBeInTheDocument();
        await waitFor(() => expect(access()).not.toBeChecked());
        expect(screen.getByText('знято вручну')).toBeInTheDocument();
    });

    it('holds the row in flight, so a double click cannot send two PUTs', async () => {
        // Never settles: a second impatient tap used to send a second request.
        vi.mocked(adminApi.setWorkerPermission).mockReturnValue(new Promise(() => undefined));
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('switch', { name: /Доступ до панелі/ }));
        await waitFor(() => expect(access()).toBeDisabled());
        await userEvent.click(access());

        expect(adminApi.setWorkerPermission).toHaveBeenCalledTimes(1);
        // Only that row since 11.09.2026: ticking five rights is five clicks,
        // not five waits for the whole matrix to come back.
        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeEnabled();
    });

    /** Five rights the viewer holds, so none of them is greyed for reach. */
    const FIVE = [
        { code: 'access_control_panel', label: 'Доступ до панелі керування' },
        { code: 'print_labels', label: 'Друкує етикетки' },
        { code: 'register_workers', label: 'Реєструє працівників' },
        { code: 'export_salary', label: 'Вивантажує зарплату' },
        { code: 'view_all_logs', label: 'Бачить усі журнали' },
    ];

    it('says a burst of five ticks in one toast, and keeps all five ticked', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({ all_permissions: FIVE, viewer_permissions: FIVE.map((p) => p.code) }),
        );
        // Held until all five are sent, then answered together — the burst is
        // the clicks, and none of them may be reported on its own. Each answer
        // describes only its own right, so a client that wrote each answer's
        // whole arrays would end up with one right ticked, not five.
        const releases: (() => void)[] = [];
        vi.mocked(adminApi.setWorkerPermission).mockImplementation(
            (_id, code, enabled) =>
                new Promise((resolve) => {
                    releases.push(() =>
                        resolve({
                            status: 'success',
                            data: {
                                changed: true,
                                sessions_ended: 0,
                                granted: enabled ? [code] : [],
                                revoked: [],
                                effective: enabled ? [code] : [],
                            },
                        }),
                    );
                }),
        );
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        for (const { label } of FIVE) {
            await userEvent.click(await screen.findByRole('switch', { name: new RegExp(label) }));
        }
        expect(adminApi.setWorkerPermission).toHaveBeenCalledTimes(5);
        expect(screen.queryByText(/Права оновлено/)).not.toBeInTheDocument();

        // Inside act, and with the answers awaited, so the five settles land
        // before anything is asserted.
        await act(async () => {
            releases.forEach((release) => release());
            await Promise.resolve();
        });

        expect(
            await screen.findByText('Права оновлено: 5', {}, { timeout: 3000 }),
        ).toBeInTheDocument();
        expect(screen.getAllByText(/Права оновлено/)).toHaveLength(1);
        for (const { label } of FIVE) {
            expect(screen.getByRole('switch', { name: new RegExp(label) })).toBeChecked();
        }
    });

    it('reports a refusal at once, without waiting for the burst to end', async () => {
        let releaseGrant: () => void = () => undefined;
        vi.mocked(adminApi.setWorkerPermission)
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        releaseGrant = () =>
                            resolve({
                                status: 'success',
                                data: {
                                    changed: true,
                                    sessions_ended: 0,
                                    granted: ['access_control_panel'],
                                    revoked: [],
                                    effective: ['access_control_panel'],
                                },
                            });
                    }),
            )
            .mockRejectedValueOnce(new Error('Людина в архіві - права не змінюються'));
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('switch', { name: /Доступ до панелі/ }));
        await userEvent.click(screen.getByRole('switch', { name: /Друкує етикетки/ }));

        // The grant is still on its way, so the burst cannot have ended — and
        // the refusal is on screen all the same, in the server's words.
        expect(
            await screen.findByText('Людина в архіві - права не змінюються'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Права оновлено/)).not.toBeInTheDocument();

        await act(async () => {
            releaseGrant();
            await Promise.resolve();
        });
        expect(
            await screen.findByText('Права оновлено: 1', {}, { timeout: 3000 }),
        ).toBeInTheDocument();
    });

    it('greys the break-glass pair on a «Директор» wearer, with the reason', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                base: ['access_control_panel'],
                effective: ['access_control_panel'],
                locked: ['access_control_panel'],
            }),
        );
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(
            await screen.findByRole('switch', { name: /Доступ до панелі керування/ }),
        ).toBeDisabled();
        expect(
            screen.getByText('«Директор» - аварійний доступ, це право незнімне'),
        ).toBeInTheDocument();
    });

    it('a right the viewer does not hold is grey to grant, live to revoke', async () => {
        // Granting needs the right in the viewer's own hands; taking away does
        // not — the server draws the same line in set_worker_permission.
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                all_permissions: [{ code: 'delete_workers', label: 'Видаляє працівників' }],
                viewer_permissions: ['access_control_panel'],
            }),
        );
        const { unmount } = renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(await screen.findByRole('switch', { name: /Видаляє працівників/ })).toBeDisabled();
        expect(screen.getByText('Цього права немає у вас')).toBeInTheDocument();
        unmount();

        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                all_permissions: [{ code: 'delete_workers', label: 'Видаляє працівників' }],
                viewer_permissions: ['access_control_panel'],
                base: ['delete_workers'],
                effective: ['delete_workers'],
            }),
        );
        renderDossier({ canManageSystem: true });

        const held = await screen.findByRole('switch', { name: /Видаляє працівників/ });
        expect(held).toBeChecked();
        expect(held).toBeEnabled();
    });

    it('renders the refusal the server sent and freezes every checkbox', async () => {
        // Your own card, or a peer's at your own rank — the sentence is the
        // server's, and the panel only has to say it before a click, not after.
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                editable: false,
                refusal: 'Свої права може змінити лише інший керівник',
            }),
        );
        renderDossier({ canManageSystem: true, viewerCode: '007' });
        await showTab('Права');

        expect(
            await screen.findByText('Свої права може змінити лише інший керівник'),
        ).toBeInTheDocument();
        expect(screen.getByRole('switch', { name: /Доступ до панелі керування/ })).toBeDisabled();
        expect(screen.getByRole('switch', { name: /Друкує етикетки/ })).toBeDisabled();
    });
});

/**
 * «Права» stopped being one right on 27.08.2026, and D1 finished the split:
 * the tab is the personal-rights matrix and nothing else, so the one right
 * that edits the matrix — `assign_roles` — is the one that opens it.
 * `manage_system` keeps the visibility and stealth blocks on «Дані» and the
 * «Системні ролі» section elsewhere; here it opens nothing.
 */
describe('the person page rights tab gate', () => {
    it('opens for assign_roles alone, matrix included', async () => {
        renderDossier({ canAssignRoles: true, canManageSystem: false });
        await showTab('Права');

        expect(await screen.findByText('База:')).toBeInTheDocument();
        expect(
            await screen.findByRole('switch', { name: /Доступ до панелі керування/ }),
        ).toBeInTheDocument();
    });

    it('names whose right it is for manage_system alone, and asks the server for nothing', async () => {
        // «Л-2d», fix 6: the tab is built for every reader now. A tab that was
        // simply absent on one card and present on another is the «rights read
        // differently on different screens» complaint said in tabs — so it
        // stays and says the rule instead of disappearing.
        renderDossier({ canManageSystem: true, canAssignRoles: false });

        expect(await screen.findByRole('tab', { name: 'Права' })).toBeInTheDocument();
        await showTab('Права');
        expect(await screen.findByText('Права цієї людини змінює не ви')).toBeInTheDocument();
        expect(screen.getByText(/має право «Призначає ролі»/)).toBeInTheDocument();
        // The matrix is not drawn, so neither request is made: a tab that says
        // whose right it is must not also fetch the rights.
        expect(staffApi.getSystemRoles).not.toHaveBeenCalled();
        expect(adminApi.getWorkerRights).not.toHaveBeenCalled();
    });

    it('asks for the bundle names once the viewer may assign', async () => {
        renderDossier({ canAssignRoles: true });

        await waitFor(() => {
            expect(staffApi.getSystemRoles).toHaveBeenCalled();
        });
    });
});

/**
 * «Може відмічати себе» on a solderer's card — the owner, 27.08.2026.
 *
 * The switch decides whether somebody appears in the attendance list THEY are
 * looking at. A line worker never looks at one, so on their card it is a
 * control with nothing behind it. Since «Ч-2» (16.10.2026) it is drawn in
 * «Права», in the group «Явка і кабінет»; «Поза рейтингом» stood beside it
 * until «M2-31».
 */
describe('the person page self-marking switch', () => {
    const selfMark = () => screen.queryByRole('switch', { name: /Може відмічати себе/ });

    it('is not on a line worker card, among the rights that are', async () => {
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        expect(await screen.findByRole('switch', { name: /Друкує етикетки/ })).toBeInTheDocument();
        expect(selfMark()).not.toBeInTheDocument();
    });

    it('stays on a foreman card, whose own row is exactly what it adds', async () => {
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
        });
        await showTab('Права');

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
            canManageSystem: true,
        });
        await showTab('Права');

        expect(await screen.findByRole('switch', { name: /Друкує етикетки/ })).toBeInTheDocument();
        expect(selfMark()).not.toBeInTheDocument();
    });

    /**
     * Nor on an HR card on the «HR-менеджер» post's own bundle (16.10.2026):
     * the server says so through `marks_own_hours`, whichever bundle she wears.
     */
    it('is not on the card of an HR on her post’s own bundle', async () => {
        renderDossier({
            worker: {
                ...worker,
                id: 23,
                system_role: 'post_31',
                specialization: 'hr_manager',
                marks_own_hours: false,
            },
            canManageSystem: true,
        });
        await showTab('Права');

        expect(await screen.findByRole('switch', { name: /Друкує етикетки/ })).toBeInTheDocument();
        expect(selfMark()).not.toBeInTheDocument();
    });

    it('leaves «Дані» with the stealth level alone', async () => {
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
        });

        expect(await screen.findByDisplayValue('Видимий усім')).toBeInTheDocument();
        expect(screen.getByText('Видимість')).toBeInTheDocument();
        expect(selfMark()).toBeNull();
    });

    it('keeps the switch for a card keeper who may not change rights', async () => {
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
            canAssignRoles: false,
        });
        await showTab('Права');

        expect(await screen.findByText('Права цієї людини змінює не ви')).toBeInTheDocument();
        expect(selfMark()).toBeInTheDocument();
        // «M2-31»: the rating switch went with the shop-floor TV board.
        expect(screen.queryByRole('switch', { name: /Поза рейтингом/ })).toBeNull();
        expect(adminApi.getWorkerRights).not.toHaveBeenCalled();
    });
});

/**
 * Batch 10 gave stealth a reason, a deadline and an author. The reason is
 * the only trace a hidden worker leaves
 * behind, so the field has to appear the moment a level is picked — before any
 * save — and travel with the save that follows.
 */
describe('the person page stealth paperwork', () => {
    const levelThree = 'Стелс 3 - повний стелс (табелі, рейтинг, розсилки)';

    it('asks for a reason as soon as a level is picked', async () => {
        renderDossier({ canManageSystem: true });

        expect(screen.queryByLabelText(/Причина/)).not.toBeInTheDocument();
        await userEvent.selectOptions(await screen.findByDisplayValue('Видимий усім'), [
            screen.getByRole('option', { name: levelThree }),
        ]);

        expect(screen.getByLabelText(/Причина/)).toBeInTheDocument();
        expect(screen.getByLabelText(/Стелс до дати/)).toBeInTheDocument();
    });

    it('sends the reason and the deadline with the save', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ canManageSystem: true });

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
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
        });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('switch', { name: /Може відмічати себе/ }));
        // The switch is the card's field, so «Права» offers the card's save.
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(adminApi.updateWorkerProfile).toHaveBeenCalled();
        });
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({ can_mark_self: true });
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
        // on a line worker's card — see «self-marking switch» above.
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
        });

        // «Зберегти» waits for a change, so the save is carried by another field.
        await changeCode('042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'can_mark_self',
        );

        await showTab('Права');
        // Nothing unsaved yet, so «Права» offers no save of its own.
        expect(screen.queryByRole('button', { name: 'Зберегти' })).toBeNull();
        await userEvent.click(await screen.findByRole('switch', { name: /Може відмічати себе/ }));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[1]?.[1]).toMatchObject({
                can_mark_self: true,
            });
        });
        // «M2-31»: the dossier no longer sends the retired rating flag at all.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[1]?.[1]).not.toHaveProperty(
            'is_hidden_from_rating',
        );
    });

    it('carries a switch flipped on «Права» with the save pressed on «Дані»', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({
            worker: { ...worker, id: 21, system_role: 'sub_admin' },
            canManageSystem: true,
        });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('switch', { name: /Може відмічати себе/ }));
        await showTab('Дані');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => {
            expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
                can_mark_self: true,
            });
        });
    });
});

describe('the person page override-all correction', () => {
    it('sends the mark to every foreman via override-day, not a single att row', async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValue({
            status: 'success',
            message: 'Явку перезаписано в усіх бригадирів (змін: 2)',
        });
        renderDossier();
        await showTab('Явка');

        await userEvent.click(
            await screen.findByRole('button', {
                name: `Перезаписати явку за ${TODAY_WORDS} в усіх бригадирів`,
            }),
        );

        await waitFor(() => {
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, TODAY, {
                is_present: true,
                hours: 9,
                minutes: 0,
                absence_reason: null,
            });
        });
    });

    it('«Закріпити цей варіант» locks the day with that foreman’s values in one tap', async () => {
        // «Р-22», owner 25.09.2026: the manual pick is the director's lock,
        // written with the picked variant — no second mechanism, no form.
        vi.mocked(directorApi.overrideDayAttendance).mockResolvedValue({
            status: 'success',
            message: 'Явку перезаписано в усіх бригадирів (змін: 2)',
        });
        const first = liveAttendance[0]!;
        const firstMark = first.marks[0]!;
        renderDossier({
            liveAttendance: [
                {
                    ...first,
                    has_conflict: true,
                    marks: [
                        firstMark,
                        {
                            ...firstMark,
                            att_id: 43,
                            foreman: 'Бригадир Два',
                            is_present: false,
                            hours: 0,
                            live_hours: 0,
                            absence_reason: 'sick',
                        },
                    ],
                },
            ],
        });
        await showTab('Явка');

        await userEvent.click(
            await screen.findByRole('button', { name: /Закріпити варіант .* Бригадир Д/ }),
        );

        await waitFor(() => {
            expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(7, TODAY, {
                is_present: false,
                hours: 0,
                minutes: 0,
                absence_reason: 'sick',
            });
        });
    });

    // «Р-27m» (P-156 D5): another day is named in words, never as the ISO string.
    it('names a past day as dd.mm.yyyy on «Явка», never the ISO string', async () => {
        renderDossier({ attDate: '2026-11-16' });
        await showTab('Явка');

        const panel = await screen.findByRole('tabpanel');
        expect(within(panel).getByText('Відмітки за 16.11.2026')).toBeInTheDocument();
        expect(
            within(panel).getByRole('button', {
                name: 'Перезаписати явку за 16.11.2026 в усіх бригадирів',
            }),
        ).toBeInTheDocument();
        expect(panel.textContent).not.toContain('2026-11-16');
    });

    it('turns a «day_exported» refusal into the block, and the resend carries the reason', async () => {
        vi.mocked(directorApi.overrideDayAttendance)
            .mockRejectedValueOnce(
                new ApiError(409, {
                    code: 'day_exported',
                    detail: 'Табель за цей день уже зведено.',
                    work_date: '2026-11-16',
                    exported_at: '2026-11-16T15:40:00+00:00',
                    triggered_by_name: null,
                    revision: null,
                    next_revision: 1,
                    files: [],
                }),
            )
            .mockResolvedValueOnce({
                status: 'success',
                message: 'Корекцію №1 записано - файл з’явиться на Drive за хвилину.',
            });
        renderDossier({ attDate: '2026-11-16' });
        await showTab('Явка');

        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Перезаписати явку за 16.11.2026 в усіх бригадирів',
            }),
        );
        const block = await screen.findByRole('alert');
        expect(block).toHaveTextContent('Табель за 16.11.2026 зведено');
        await userEvent.type(within(block).getByLabelText('Причина'), 'лікарняний приніс');
        await userEvent.click(
            within(block).getByRole('button', { name: 'Перезаписати і сформувати корекцію №1' }),
        );

        await waitFor(() => {
            expect(directorApi.overrideDayAttendance).toHaveBeenLastCalledWith(7, '2026-11-16', {
                is_present: true,
                hours: 9,
                minutes: 0,
                absence_reason: null,
                confirm_correction: true,
                reason: 'лікарняний приніс',
            });
        });
        expect(
            await screen.findByText('Корекцію №1 записано - файл з’явиться на Drive за хвилину.'),
        ).toBeInTheDocument();
    });

    // Review 17.11: a refusal on 16.11, then ‹ to 15.11 before its read lands.
    it('drops a refusal the moment the day moves, and resends nothing onto the new day', async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValueOnce(
            new ApiError(409, {
                code: 'day_exported',
                detail: 'Табель за цей день уже зведено.',
                work_date: '2026-11-16',
                exported_at: '2026-11-16T15:40:00+00:00',
                triggered_by_name: null,
                revision: null,
                next_revision: 1,
                files: [],
            }),
        );
        const { moveTo } = renderDossier({ attDate: '2026-11-16', attendanceDay: '2026-11-16' });
        await showTab('Явка');
        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Перезаписати явку за 16.11.2026 в усіх бригадирів',
            }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent('Табель за 16.11.2026');

        // The panel is on 15.11; its read has not landed, the marks are 16.11's.
        moveTo({ attDate: '2026-11-15', attendanceDay: '2026-11-16' });
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /сформувати корекцію/ }),
        ).not.toBeInTheDocument();

        // 15.11's read lands: still nothing of 16.11's refusal.
        moveTo({ attDate: '2026-11-15', attendanceDay: '2026-11-15' });
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(directorApi.overrideDayAttendance).toHaveBeenCalledTimes(1);
        expect(directorApi.overrideDayAttendance).toHaveBeenCalledWith(
            7,
            '2026-11-16',
            expect.any(Object),
        );
    });

    it('never reports a refused write as done', async () => {
        vi.mocked(directorApi.overrideDayAttendance).mockRejectedValueOnce(
            new ApiError(403, { detail: 'Недостатньо прав для корекції явки.' }),
        );
        renderDossier({ attDate: '2026-11-16' });
        await showTab('Явка');

        await userEvent.click(
            await screen.findByRole('button', {
                name: 'Перезаписати явку за 16.11.2026 в усіх бригадирів',
            }),
        );

        expect(await screen.findByText('Недостатньо прав для корекції явки.')).toBeInTheDocument();
        expect(screen.queryByText('Явку за 16.11.2026 записано')).not.toBeInTheDocument();
    });
});

/**
 * The two password doors live on «Права», under the matrix, and open only for
 * a person who signs in with a password at all — `long_session` arrives with
 * the rights payload, so a QR-only worker's card offers neither. Neither is
 * offered on your own dossier: your own password changes in your own cabinet.
 */
describe('the person page passwords', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights({ long_session: true }));
    });

    it('offers a change that asks for the password the person still knows', async () => {
        renderDossier({ canManageSystem: true });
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
        renderDossier({ canManageSystem: true });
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
        renderDossier({ canManageSystem: true });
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

    /**
     * «СК-54» (P-187.4): one road for every password account. The confirm says
     * the same next step for a plant account and a partner, and the reset's
     * answer carries the code, which the card then reads out.
     */
    it('says the one next step and reads out the code the reset answered', async () => {
        vi.mocked(adminApi.resetWorkerPassword).mockResolvedValue({
            status: 'success',
            data: { open_until: '2026-12-11T10:30:00+02:00', code: '482913' },
        });
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('button', { name: /Скинути пароль/ }));

        const dialog = await screen.findByRole('dialog', { name: 'Скинути пароль?' });
        expect(dialog).toHaveTextContent(
            'Тестовий Працівник втратить пароль негайно, разом з усіма активними сесіями. ' +
                'Після скидання картка покаже код: прочитайте його людині, і вона придумає ' +
                'новий пароль на сайті. ' +
                'Робіть це лише тоді, коли пароль забуто або скомпрометовано.',
        );

        await userEvent.click(screen.getByRole('button', { name: 'Скинути й завершити сесії' }));

        expect(
            await screen.findByText(
                'Пароль скинуто: Тестовий П. Код для людини - на картці нижче.',
            ),
        ).toBeInTheDocument();
    });

    it('says the same next step on an external account', async () => {
        renderDossier({ canManageSystem: true, worker: { ...worker, is_external: true } });
        await showTab('Права');

        await userEvent.click(await screen.findByRole('button', { name: /Скинути пароль/ }));

        const dialog = await screen.findByRole('dialog', { name: 'Скинути пароль?' });
        expect(dialog).toHaveTextContent(
            'Після скидання картка покаже код: прочитайте його людині, і вона придумає новий ' +
                'пароль на сайті.',
        );
        expect(dialog).not.toHaveTextContent(/Вхід без QR-коду/);
    });

    it('offers nothing to a worker who signs in by scanning a QR code', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights({ long_session: false }));
        renderDossier({ canManageSystem: true });
        await showTab('Права');

        await screen.findByText('База:');
        expect(screen.queryByRole('button', { name: /Змінити пароль/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути пароль/ })).not.toBeInTheDocument();
    });

    it('offers neither on your own dossier, where the cabinet does it', async () => {
        renderDossier({ canManageSystem: true, viewerCode: '007' });
        await showTab('Права');

        await screen.findByText('База:');
        expect(screen.queryByRole('button', { name: /Змінити пароль/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути пароль/ })).not.toBeInTheDocument();
    });
});

/**
 * «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a person is archived,
 * never deleted. «Видалити» went from the dossier; «Архівувати» asks for the
 * reason — «Звільнений» or «Дубль реєстрації» — and the number stays the
 * card's for good, which the dialog says before it happens.
 */
describe('the person page taking somebody off the roster', () => {
    const founder = { ...worker, id: 1, system_role: 'super_admin' };

    beforeEach(() => {
        vi.mocked(foremanApi.archiveWorker).mockResolvedValue({
            status: 'success',
            data: { mode: 'archive', full_name: 'Тестовий Працівник', unique_code: '007' },
        });
    });

    it('archives a leaver with the number kept, and says so before it happens', async () => {
        renderDossier();

        await userEvent.click(await screen.findByRole('button', { name: /Архівувати/ }));

        expect(
            await screen.findByText(/лишається закріпленим за карткою назавжди/),
        ).toBeInTheDocument();
        expect(screen.getByRole('radio', { name: /Звільнений/ })).toHaveAttribute(
            'aria-checked',
            'true',
        );
        const dialog = screen.getByRole('dialog', { name: /Архівувати Тестовий Працівник/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        await waitFor(() => {
            expect(foremanApi.archiveWorker).toHaveBeenCalledWith(7, 'dismissed');
        });
    });

    it('archives a duplicate registration under its own reason', async () => {
        renderDossier();

        await userEvent.click(await screen.findByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('radio', { name: /Дубль реєстрації/ }));
        const dialog = screen.getByRole('dialog', { name: /Архівувати Тестовий Працівник/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Архівувати' }));

        await waitFor(() => {
            expect(foremanApi.archiveWorker).toHaveBeenCalledWith(7, 'duplicate');
        });
    });

    it('offers no hard delete at all', async () => {
        renderDossier();

        expect(await screen.findByRole('button', { name: /Архівувати/ })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Видалити' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Видалити назавжди/ })).not.toBeInTheDocument();
    });

    it('sends nothing when the dialog is dismissed', async () => {
        renderDossier();

        await userEvent.click(await screen.findByRole('button', { name: /Архівувати/ }));
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(foremanApi.archiveWorker).not.toHaveBeenCalled();
    });

    it('offers no archive for the very first account', async () => {
        renderDossier({ worker: founder });

        // The founder must not leave the roster by any door.
        expect(await screen.findByRole('button', { name: 'Творець' })).toBeDisabled();
    });

    it('draws no archive button for a viewer without archive_workers', async () => {
        // It used to be drawn for anybody who could open the dossier and tease
        // a 403 — the owner's «дыры в безопасности» list, 28.08.2026.
        renderDossier({ canArchive: false });

        expect(await screen.findByRole('button', { name: 'Зберегти' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Архівувати/ })).not.toBeInTheDocument();
    });
});

describe('the person page personal finances', () => {
    it('offers no rate inputs, not even to «Директор»', () => {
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
describe('the person page attendance corrections', () => {
    it('offers both controls to whoever may use them', async () => {
        renderDossier({ canOverrideAttendance: true });
        await showTab('Явка');

        expect(await screen.findByRole('button', { name: /Скинути явку/ })).toBeInTheDocument();
        expect(
            screen.getByText(`Корекція явки за ${TODAY_WORDS} (всі бригадири)`),
        ).toBeInTheDocument();
    });

    // «M2-21a»: «HR never marks herself» reaches the override and the reset.
    it('offers neither on her own card to somebody barred from marking herself', async () => {
        renderDossier({
            worker: { ...worker, marks_own_hours: false },
            viewerCode: worker.unique_code,
            canOverrideAttendance: true,
        });
        await showTab('Явка');

        expect(await screen.findByText('Відмітки за сьогодні')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути явку/ })).not.toBeInTheDocument();
        expect(
            screen.queryByText(`Корекція явки за ${TODAY_WORDS} (всі бригадири)`),
        ).not.toBeInTheDocument();
    });

    it('leaves both on her card for somebody else, and on the card of who may mark himself', async () => {
        const first = renderDossier({
            worker: { ...worker, marks_own_hours: false },
            viewerCode: '999',
            canOverrideAttendance: true,
        });
        await showTab('Явка');
        expect(await screen.findByRole('button', { name: /Скинути явку/ })).toBeInTheDocument();
        first.unmount();

        renderDossier({
            worker: { ...worker, marks_own_hours: true },
            viewerCode: worker.unique_code,
            canOverrideAttendance: true,
        });
        await showTab('Явка');
        expect(await screen.findByRole('button', { name: /Скинути явку/ })).toBeInTheDocument();
    });

    it('offers neither without the right', async () => {
        renderDossier({ canOverrideAttendance: false });
        await showTab('Явка');

        // The dossier itself still opens, and the marks are still readable —
        // that is the read right, and taking it away would blind the foreman.
        expect(await screen.findByText('Відмітки за сьогодні')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Скинути явку/ })).not.toBeInTheDocument();
        expect(
            screen.queryByText(`Корекція явки за ${TODAY_WORDS} (всі бригадири)`),
        ).not.toBeInTheDocument();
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
describe('the person page tabs', () => {
    it('opens on «Дані», with the marks a click away rather than below', async () => {
        renderDossier();

        expect(await screen.findByRole('tab', { name: 'Дані' })).toHaveAttribute(
            'aria-selected',
            'true',
        );
        expect(screen.queryByText('Відмітки за сьогодні')).not.toBeInTheDocument();

        await showTab('Явка');
        expect(await screen.findByText('Відмітки за сьогодні')).toBeInTheDocument();
    });

    it('still offers the «Права» tab to a viewer who cannot hand any out', () => {
        // «Л-2d», fix 6 reversed the old rule: the tab used to be absent
        // without `assign_roles`, so the same card carried four tabs for one
        // reader and five for another with nothing saying why.
        renderDossier({ canAssignRoles: false });

        expect(screen.getByRole('tab', { name: 'Дані' })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: 'Права' })).toBeInTheDocument();
    });

    it('falls back to «Дані» when the remembered tab is one this viewer cannot see', async () => {
        // A director's own browser, opened next by a foreman standing at it.
        // «Оплати» is the tab behind a right now that «Права» is always built.
        window.localStorage.setItem('director_person_tab', JSON.stringify('pay'));
        renderDossier({ canSeePay: false });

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
describe('the person page contacts', () => {
    it('shows what the server holds, once it answers', async () => {
        vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
            phone: '+380671112233',
            email: 'ivan@example.com',
        });
        renderDossier({ canEditContacts: true });

        expect(await screen.findByDisplayValue('+380671112233')).toBeInTheDocument();
        expect(screen.getByDisplayValue('ivan@example.com')).toBeInTheDocument();
    });

    it('keeps the table password and badge from HR, who has the contacts but not the panel', async () => {
        vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({ phone: null, email: null });
        renderDossier({ canEditContacts: true, canSetTableSignIn: false });

        expect(await screen.findByLabelText('Телефон')).toBeInTheDocument();
        expect(screen.queryByText('Пароль для входу за столом')).not.toBeInTheDocument();
        expect(screen.queryByText('Бейдж для входу за столом')).not.toBeInTheDocument();
        expect(adminApi.getWorkerStationPin).not.toHaveBeenCalled();
        expect(adminApi.getWorkerBadge).not.toHaveBeenCalled();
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
        await changeCode('042');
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
        await changeCode('042');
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
describe('the person page photograph', () => {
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
            new Error('Файл завеликий - оберіть фото до 10 МБ'),
        );
        renderDossier({ canEditContacts: true });
        await screen.findByLabelText('ID-код');

        await userEvent.upload(screen.getByLabelText('Фото працівника'), aPhotograph());

        expect(await screen.findByText(/Файл завеликий/)).toBeInTheDocument();
        expect(face()).toBeNull();
    });
});

/**
 * «Оформлення» over the blur — the same field «Люди» draws as a page, from the
 * same hook, so a save from either frame carries the same payload.
 */
describe('the person page employment', () => {
    /** The subject as EXPORT_SALARY sees them: the office column arrived. */
    const filed = (kind: 'official' | 'unofficial' | 'trainee' | null): StaffMember => ({
        ...worker,
        employment_kind: kind,
    });

    it('shows what the office filed and sends a change to it', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: filed('trainee') });

        const field = await screen.findByLabelText('Оформлення');
        expect(field).toHaveValue('trainee');

        await userEvent.selectOptions(field, 'unofficial');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            employment_kind: 'unofficial',
        });
    });

    it('offers all three answers, «Стажер» included', async () => {
        renderDossier({ worker: filed(null) });

        const field = await screen.findByLabelText('Оформлення');
        expect([...field.querySelectorAll('option')].map((o) => o.textContent)).toEqual([
            'Не вказано',
            'Офіційно',
            'Неофіційно',
            'Стажер',
        ]);
    });

    it('is not drawn at all when the column never reached the viewer', async () => {
        // `worker` itself carries no `employment_kind` key — a foreman's copy
        // of the roster. Absent is «not yours to see», and a field nobody was
        // sent a value for must not be a field that can send one.
        renderDossier();

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
    });

    it('leaves an untouched filing out of the save', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: filed('official') });

        await screen.findByLabelText('Оформлення');
        await changeCode('042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).not.toHaveProperty(
            'employment_kind',
        );
    });

    /**
     * The owner, 11.09.2026: a trainee post should put «Стажер» in the field.
     * A suggestion only — the columns stay independent (docs/database.md).
     */
    describe('and a trainee post', () => {
        const SUGGESTED =
            'Посада стажерська - оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.';

        beforeEach(() => {
            vi.mocked(staffApi.getSpecializations).mockResolvedValue({
                posts: [
                    { value: 'solderer', label: 'Паяльщик' },
                    { value: 'trainee_solderer', label: 'Стажер паяльщик', is_trainee: true },
                ],
            });
        });

        async function pickTraineePost() {
            // Waits for the dictionary: until it lands the current post
            // renders through the disabled fallback option.
            const post = await screen.findByDisplayValue('Паяльщик');
            await userEvent.selectOptions(post, 'trainee_solderer');
        }

        it('suggests «Стажер» for a filing nobody has made yet', async () => {
            renderDossier({ worker: filed(null) });
            await pickTraineePost();

            expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');
            expect(screen.getByText(SUGGESTED)).toBeInTheDocument();
        });

        it('never overwrites a filing that is there, and says the mismatch is allowed', async () => {
            renderDossier({ worker: filed('official') });
            await pickTraineePost();

            expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
            expect(
                screen.getByText('Посада стажерська, а оформлення - «Офіційно». Це дозволено.'),
            ).toBeInTheDocument();
        });

        it('takes its own suggestion back when an ordinary post is picked again', async () => {
            renderDossier({ worker: filed(null) });
            await pickTraineePost();

            await userEvent.selectOptions(screen.getByDisplayValue('Стажер паяльщик'), 'solderer');

            expect(screen.getByLabelText('Оформлення')).toHaveValue('');
            expect(screen.queryByText(SUGGESTED)).not.toBeInTheDocument();
        });
    });
});

/**
 * What only the HR manager's «Картка працівника» carried, before it folded
 * into the person page («Р-27d» 3d-1): the name, «Працює з», «Дата виходу»,
 * the blanks «До заповнення» rings, and the «Прохід» line.
 */
describe('the person page and the fields the HR card carried', () => {
    /**
     * A date the calendar cannot overtake: «Дата виходу» is drawn only for
     * somebody who has not started yet, so a literal future date stops being
     * one and takes the field away with it (two tests broke on 02.09.2026).
     */
    const inDays = (n: number) => {
        const day = new Date();
        day.setDate(day.getDate() + n);
        return day.toISOString().slice(0, 10);
    };
    const STARTS_SOON = inDays(30);
    const STARTS_LATER = inDays(44);

    beforeEach(() => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
    });

    it('corrects a name, collapsing the spaces somebody typed', async () => {
        renderDossier({ canEditContacts: true });

        const name = await screen.findByLabelText('Прізвище, ім’я, по батькові');
        await userEvent.clear(name);
        await userEvent.type(name, 'Петренко  Іван');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            full_name: 'Петренко Іван',
        });
    });

    it('offers no name field to a viewer who may not edit the card', async () => {
        renderDossier({ canEditContacts: false });

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Прізвище, ім’я, по батькові')).not.toBeInTheDocument();
    });

    it('does not offer a start date to somebody who already works here', async () => {
        // Since 27.08.2026 a future hire waits IN the archive until the
        // morning the date names, so «Дата виходу» belongs to somebody who has
        // not arrived (the owner, 27.08.2026).
        renderDossier({ canEditContacts: true });

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Дата виходу')).not.toBeInTheDocument();
    });

    it('moves a start date that has not arrived yet', async () => {
        renderDossier({ canEditContacts: true, worker: { ...worker, starts_on: STARTS_SOON } });

        const field = await screen.findByLabelText('Дата виходу');
        await userEvent.clear(field);
        await userEvent.type(field, typedDay(STARTS_LATER));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: STARTS_LATER,
        });
    });

    it('offers the stored start date back for cancelling', async () => {
        renderDossier({ canEditContacts: true, worker: { ...worker, starts_on: STARTS_SOON } });

        const field = await screen.findByLabelText('Дата виходу');
        expect(field).toHaveValue(typedDay(STARTS_SOON));
        await userEvent.clear(field);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        // null, not an omitted key: «вже працює» is an answer.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: null,
        });
    });

    it('draws no «Перший робочий день» for a viewer the office column was never sent to', async () => {
        renderDossier();

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByLabelText('Перший робочий день')).not.toBeInTheDocument();
    });

    it('sends «Оформлення» and «Перший робочий день» once the office fills them in', async () => {
        renderDossier({
            worker: { ...worker, employment_kind: null, employed_since: null },
        });

        await userEvent.selectOptions(await screen.findByLabelText('Оформлення'), 'official');
        await userEvent.type(screen.getByLabelText('Перший робочий день'), '01.04.2019');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            employment_kind: 'official',
            employed_since: '2019-04-01',
        });
    });

    it('leaves an untouched «Працює з» out of the payload', async () => {
        renderDossier({
            worker: {
                ...worker,
                employment_kind: 'official',
                employed_since: '2019-04-01',
            },
        });

        const code = await screen.findByLabelText('ID-код');
        await userEvent.clear(code);
        await userEvent.type(code, '042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        expect(payload).not.toHaveProperty('employment_kind');
        expect(payload).not.toHaveProperty('employed_since');
    });

    it('rings the fields «До заповнення» named, and no others', async () => {
        renderDossier({
            canEditContacts: true,
            worker: { ...worker, employment_kind: null, employed_since: null },
            highlightFields: ['phone', 'employment_kind'],
        });

        await waitFor(() => expect(screen.getByLabelText('Телефон')).not.toBeDisabled());
        expect(screen.getByLabelText('Телефон')).toHaveClass('border-warning');
        expect(screen.getByLabelText('Оформлення')).toHaveClass('border-warning');
        expect(screen.getByLabelText('ID-код')).not.toHaveClass('border-warning');
    });

    it('rings nothing when the page was opened the ordinary way', async () => {
        renderDossier({ canEditContacts: true });

        await waitFor(() => expect(screen.getByLabelText('Телефон')).not.toBeDisabled());
        expect(screen.getByLabelText('Телефон')).not.toHaveClass('border-warning');
    });

    it('draws the «Прохід» line from the roster row («ХК-3»)', async () => {
        renderDossier({
            worker: {
                ...worker,
                door: { status: 'pending', since: null, face: null, error: null },
            },
        });

        expect(await screen.findByText('Прохід: очікує синхронізації')).toBeInTheDocument();
    });

    it('draws no «Прохід» line for a person the portal mirror does not hold', async () => {
        renderDossier({ worker: { ...worker, door: null } });

        expect(await screen.findByLabelText('ID-код')).toBeInTheDocument();
        expect(screen.queryByText(/^Прохід:/)).not.toBeInTheDocument();
    });
});

/**
 * The page's own tab row («Р-27d» 3d-1, R4): in place of the section's, one
 * row about the person — never a third level under «Люди».
 */
describe('the person page tab row', () => {
    it('draws «Дані · Явка · Виробіток · Сканування · Оплати · Права · Журнал» for every right', () => {
        renderDossier({ canSeePay: true, canViewProduction: true, canReadJournal: true });

        expect(
            within(screen.getByRole('tablist', { name: 'Про людину' }))
                .getAllByRole('tab')
                .map((tab) => tab.textContent),
        ).toEqual(['Дані', 'Явка', 'Виробіток', 'Сканування', 'Оплати', 'Права', 'Журнал']);
    });

    it('leaves out only the tabs behind a right the reader lacks', () => {
        renderDossier({ canSeePay: false, canViewProduction: false, canReadJournal: false });

        expect(
            within(screen.getByRole('tablist', { name: 'Про людину' }))
                .getAllByRole('tab')
                .map((tab) => tab.textContent),
        ).toEqual(['Дані', 'Явка', 'Виробіток', 'Права']);
    });

    it('names the person as the page’s one heading', () => {
        renderDossier();

        expect(
            screen.getByRole('heading', { level: 1, name: 'Тестовий Працівник' }),
        ).toBeInTheDocument();
    });
});

/**
 * «Кнопка доступу до панелі керування не рабочая вообще» — the owner, batch 10.
 *
 * Moved from «Огляд»'s dossier dialog with the card («Р-27d» 3d-1). The grant
 * is a personal checkbox in the rights matrix, settled on the arrays the PUT
 * itself answers with: what the server confirmed stays on screen, and the
 * roster refetch that follows cannot undo it.
 */
describe('the person page keeps a grant through a refetch', () => {
    it('keeps the access the server just granted, whatever the next roster says', async () => {
        vi.mocked(adminApi.getWorkerRights).mockResolvedValue(
            rights({
                all_permissions: [
                    { code: 'access_control_panel', label: 'Доступ до панелі керування' },
                ],
                viewer_permissions: ['access_control_panel'],
            }),
        );
        vi.mocked(adminApi.setWorkerPermission).mockResolvedValue({
            status: 'success',
            data: {
                changed: true,
                sessions_ended: 0,
                granted: ['access_control_panel'],
                revoked: [],
                effective: ['access_control_panel'],
            },
        });
        const view = renderDossier({ canAssignRoles: true });

        await showTab('Права');
        const accessSwitch = () =>
            screen.getByRole('switch', { name: /Доступ до панелі керування/ });
        expect(
            await screen.findByRole('switch', { name: /Доступ до панелі керування/ }),
        ).not.toBeChecked();

        await userEvent.click(accessSwitch());

        await waitFor(() =>
            expect(adminApi.setWorkerPermission).toHaveBeenCalledWith(
                worker.id,
                'access_control_panel',
                true,
            ),
        );
        await waitFor(() => expect(accessSwitch()).toBeChecked());

        // A fresh roster row, the way the invalidation delivers one: the matrix
        // reads its own payload, not the roster.
        view.rerender(
            <PersonPageBody
                worker={{ ...worker }}
                canManageSystem={false}
                canReadJournal={false}
                canAssignRoles
                canEditContacts={false}
                canOverrideAttendance
                canSeePay={false}
                canViewProduction={false}
                canArchive
                viewerCode={null}
                viewerRole="super_admin"
                onClosed={vi.fn()}
                loadData={vi.fn()}
                liveAttendance={liveAttendance}
                attDate={TODAY}
            />,
        );

        expect(accessSwitch()).toBeChecked();
    });
});

/**
 * «Зберегти» on «Дані» waits for a change, as HR's old «Картка працівника» did
 * (owner, 13.11.2026). Compared by value: a field typed back is no change.
 */
describe('the person page save waits for a change', () => {
    const saveButton = () => screen.getByRole('button', { name: 'Зберегти' });

    it('is grey on an untouched card, and says why', async () => {
        renderDossier({ canEditContacts: true });

        await screen.findByLabelText('ID-код');
        expect(saveButton()).toBeDisabled();
        expect(saveButton()).toHaveAccessibleDescription('Змін немає');
    });

    it('wakes on the first change', async () => {
        renderDossier({ canEditContacts: true });

        await changeCode('042');

        expect(saveButton()).toBeEnabled();
        expect(screen.queryByText('Змін немає')).not.toBeInTheDocument();
    });

    it('greys again when the change is typed back to what was loaded', async () => {
        renderDossier({ canEditContacts: true });

        await changeCode('042');
        expect(saveButton()).toBeEnabled();
        await changeCode('007');

        expect(saveButton()).toBeDisabled();
        expect(screen.getByText('Змін немає')).toBeInTheDocument();
    });

    it('greys again after a save the server accepted', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ canEditContacts: true });

        const name = await screen.findByLabelText('Прізвище, ім’я, по батькові');
        await userEvent.clear(name);
        await userEvent.type(name, 'Петренко Іван');
        await userEvent.click(saveButton());

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(saveButton()).toBeDisabled());
        expect(screen.getByText('Змін немає')).toBeInTheDocument();
        // The saved name is the new baseline, and the heading reads it.
        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Петренко Іван');
    });

    it('greys again after a saved phone, before the contacts are read back', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        vi.mocked(adminApi.getWorkerContacts)
            .mockResolvedValueOnce({ phone: null, email: null })
            .mockResolvedValue({ phone: '+380990001122', email: null });
        renderDossier({ canEditContacts: true });

        const phone = await screen.findByLabelText('Телефон');
        await waitFor(() => expect(phone).toBeEnabled());
        await userEvent.type(phone, '+380990001122');
        expect(saveButton()).toBeEnabled();
        await userEvent.click(saveButton());

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(saveButton()).toBeDisabled());
        expect(phone).toHaveValue('+380990001122');
    });

    it('stays live after a refusal, keeps what was typed and says the reason', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new Error('Цей ID-код уже має інша людина'),
        );
        renderDossier({ canEditContacts: true });

        await changeCode('042');
        await userEvent.click(saveButton());

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Цей ID-код уже має інша людина',
        );
        expect(saveButton()).toBeEnabled();
        expect(screen.getByLabelText('ID-код')).toHaveValue('042');
    });
});

/** Any of the three names the kind's date goes by on the card («Ж-11»). */
const KIND_DATE = /^(Офіційно|Неофіційно|Стажується) з$/;

/**
 * The kind's date («Ж-9b», P-138 D6; named by the kind since «Ж-11»): the day
 * the paper counts «Оформлення» from. A list by kind for a past day reads it,
 * so a correction of the date alone is a save of its own; an untouched field
 * sends nothing and a changed kind then counts from today on the server.
 */
describe('PersonPageBody and the date of the kind', () => {
    const filed = {
        ...worker,
        employment_kind: 'unofficial',
        employment_kind_since: '2026-09-01',
    } as StaffMember;

    it('shows the date the kind counts from and sends a corrected one alone', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: filed, canEditContacts: true });

        const since = await screen.findByLabelText('Неофіційно з');
        expect(since).toHaveValue(typedDay('2026-09-01'));
        enterDay(since, '2026-08-20');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({ employment_kind_since: '2026-08-20' });
        expect(payload).not.toHaveProperty('employment_kind');
    });

    it('sends no date for a save that did not touch it', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: filed, canEditContacts: true });

        await changeCode('042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).not.toHaveProperty('employment_kind_since');
    });

    it('sends a changed kind together with the date typed for it', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
        renderDossier({ worker: filed, canEditContacts: true });

        await userEvent.selectOptions(await screen.findByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), '2026-10-05');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalledTimes(1));
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1];
        expect(payload).toMatchObject({
            employment_kind: 'official',
            employment_kind_since: '2026-10-05',
        });
    });

    it('says the refusal in the server words and keeps what was typed', async () => {
        // Invariant 29: a write the server refused is never reported as done.
        const refusal = 'Раніше, 01.09.2026, оформлення вже змінювали - дата має бути пізнішою';
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new ApiError(422, { detail: refusal }),
        );
        renderDossier({ worker: filed, canEditContacts: true });

        await userEvent.selectOptions(await screen.findByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), '2026-08-20');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
        expect(screen.getByLabelText('Офіційно з')).toHaveValue(typedDay('2026-08-20'));
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeEnabled();
    });

    it.each([
        ['official', 'Офіційно з', 'Дата з наказу чи договору. Не пізніше сьогодні'],
        ['unofficial', 'Неофіційно з', 'Перший день неофіційної роботи. Не пізніше сьогодні'],
        ['trainee', 'Стажується з', 'Перший день стажування. Не пізніше сьогодні'],
    ] as const)('names the date of «%s» «%s» («Ж-11»)', async (kind, label, hint) => {
        renderDossier({
            worker: { ...filed, employment_kind: kind },
            canEditContacts: true,
        });

        expect(await screen.findByLabelText(label)).toHaveValue(typedDay('2026-09-01'));
        expect(screen.getAllByLabelText(KIND_DATE)).toHaveLength(1);
        // The hint follows the kind too: «з наказу чи договору» under
        // «Неофіційно з» read as an official hire (owner, 18.12.2026).
        expect(screen.getByText(hint)).toBeInTheDocument();
    });

    it('draws no date while the kind is «не вказано»', async () => {
        renderDossier({
            worker: { ...filed, employment_kind: null, employment_kind_since: null },
            canEditContacts: true,
        });

        expect(await screen.findByLabelText('Оформлення')).toHaveValue('');
        expect(screen.queryByLabelText(KIND_DATE)).not.toBeInTheDocument();
    });

    it('rings the date when «До заповнення» asked for it', async () => {
        renderDossier({
            worker: { ...filed, employment_kind_since: null },
            canEditContacts: true,
            highlightFields: ['employment_kind_since'],
        });

        expect(await screen.findByLabelText('Неофіційно з')).toHaveClass('border-warning');
        expect(screen.getByLabelText('Оформлення')).not.toHaveClass('border-warning');
    });

    it('is not drawn where «Оформлення» never arrived', async () => {
        // A foreman's copy of the roster: neither field, so neither can be sent
        // (the server refuses both to anyone without EXPORT_SALARY as well).
        renderDossier({ canEditContacts: true });

        await screen.findByLabelText('ID-код');
        expect(screen.queryByLabelText(KIND_DATE)).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
    });
});

/**
 * «Ж-9» (P-154 B3): the card says what the base holds — one quiet line, the
 * date-shift hint, and «Скасувати останню зміну» with no confirmation; the
 * fields are redrawn from the server's answer and a refusal is said in the
 * server's words (invariant 29).
 */
describe('PersonPageBody «Оформлення» history', () => {
    const changed = {
        ...worker,
        employment_kind: 'official',
        employment_kind_since: '2026-10-07',
        employment_previous: { kind: 'unofficial', since: '2026-09-17' },
    } as StaffMember;

    it('draws the line and the button for a person with a run before', async () => {
        renderDossier({ worker: changed, canEditContacts: true });

        expect(
            await screen.findByText('Офіційно з 07.10.2026 · до того Неофіційно з 17.09.2026'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Скасувати останню зміну' })).toBeEnabled();
    });

    it('offers no cancel for a first run', async () => {
        renderDossier({
            worker: { ...changed, employment_previous: null },
            canEditContacts: true,
        });

        expect(await screen.findByText('Офіційно з 07.10.2026')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Скасувати останню зміну' }),
        ).not.toBeInTheDocument();
    });

    it('shows how far a typed date moves «Діє з» before it is saved', async () => {
        renderDossier({ worker: changed, canEditContacts: true });

        enterDay(await screen.findByLabelText('Офіційно з'), '2026-11-06');

        expect(
            screen.getByText('Було з 07.10.2026 - стане з 06.11.2026: на 30 днів пізніше'),
        ).toBeInTheDocument();
    });

    it('cancels without asking and redraws the fields from the answer', async () => {
        vi.mocked(adminApi.undoEmploymentChange).mockResolvedValue({
            employment_kind: 'unofficial',
            employment_kind_since: '2026-09-17',
            employment_previous: null,
        });
        renderDossier({ worker: changed, canEditContacts: true });

        await userEvent.click(
            await screen.findByRole('button', { name: 'Скасувати останню зміну' }),
        );

        expect(
            await screen.findByText('Зміну скасовано: знову «Неофіційно» з 17.09.2026'),
        ).toBeInTheDocument();
        expect(adminApi.undoEmploymentChange).toHaveBeenCalledWith(7);
        expect(screen.getByLabelText('Оформлення')).toHaveValue('unofficial');
        expect(screen.getByLabelText('Неофіційно з')).toHaveValue(typedDay('2026-09-17'));
        expect(screen.getByText('Неофіційно з 17.09.2026')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Скасувати останню зміну' }),
        ).not.toBeInTheDocument();
    });

    it('says a refused cancel in the server words and changes nothing', async () => {
        const refusal =
            'Скасовувати нічого: це перше оформлення в історії. Щоб прибрати його, оберіть «не вказано».';
        vi.mocked(adminApi.undoEmploymentChange).mockRejectedValue(
            new ApiError(409, { detail: refusal }),
        );
        renderDossier({ worker: changed, canEditContacts: true });

        await userEvent.click(
            await screen.findByRole('button', { name: 'Скасувати останню зміну' }),
        );

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
        expect(screen.getByLabelText('Офіційно з')).toHaveValue(typedDay('2026-10-07'));
    });

    it('redraws the line from the block the save answers', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: {
                rights_reset: null,
                employment: {
                    employment_kind: 'trainee',
                    employment_kind_since: '2026-11-01',
                    employment_previous: { kind: 'official', since: '2026-10-07' },
                },
            },
        });
        renderDossier({ worker: changed, canEditContacts: true });

        await userEvent.selectOptions(await screen.findByLabelText('Оформлення'), 'trainee');
        enterDay(screen.getByLabelText('Стажується з'), '2026-11-01');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText('Стажер з 01.11.2026 · до того Офіційно з 07.10.2026'),
        ).toBeInTheDocument();
    });

    it('hides the cancel from a reader who cannot save the field, and keeps the line', async () => {
        renderDossier({ worker: changed, canEditContacts: false });

        expect(
            await screen.findByText('Офіційно з 07.10.2026 · до того Неофіційно з 17.09.2026'),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Скасувати останню зміну' }),
        ).not.toBeInTheDocument();
    });

    it('draws none of it where «Оформлення» never arrived', async () => {
        renderDossier({ canEditContacts: true });

        await screen.findByLabelText('ID-код');
        expect(
            screen.queryByRole('button', { name: 'Скасувати останню зміну' }),
        ).not.toBeInTheDocument();
    });
});

/**
 * «Ж-13» (P-239): the plant's HR officer after `assign_roles` left her bundle.
 * Her card opens on every tab it draws for her without one request behind
 * `assign_roles` (GET /admin/roles, the rights payload, the single-right
 * switch, «Повернути права посади»), and the post field offers the plain
 * posts alone, the person's present post kept as a disabled row.
 */
describe('the card for a reader shaped like the plant’s HR officer', () => {
    const presentPostNote = 'змінює керівник зміни, груп-лідер, директор або програміст';
    const senior = { ...worker, specialization: 'senior_welder', system_role: 'post_11' };

    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльщик', default_role_rank: 0, assignable: true },
                { value: 'welder', label: 'Зварник', default_role_rank: 0, assignable: true },
                {
                    value: 'senior_welder',
                    label: 'Старший зварник',
                    default_role_rank: 1,
                    assignable: false,
                },
                { value: 'director', label: 'Директор', default_role_rank: 6, assignable: false },
            ],
            viewerRank: 4,
            assignsOffice: false,
            presentPostNote,
        });
    });

    function renderForHr(subject: StaffMember = worker) {
        return renderDossier({
            worker: subject,
            canAssignRoles: false,
            canEditContacts: true,
            canOverrideAttendance: true,
            canArchive: true,
            viewerRole: 'hr',
        });
    }

    it('opens every tab without asking for anything behind assign_roles', async () => {
        renderForHr();

        await screen.findByRole('option', { name: 'Паяльщик' });
        await showTab('Явка');
        await showTab('Права');
        await showTab('Дані');

        expect(staffApi.getSystemRoles).not.toHaveBeenCalled();
        expect(adminApi.getWorkerRights).not.toHaveBeenCalled();
        expect(adminApi.setWorkerPermission).not.toHaveBeenCalled();
        expect(adminApi.applyPostBaseRights).not.toHaveBeenCalled();
    });

    it('offers the plain posts alone on a plain person', async () => {
        renderForHr();

        expect(await screen.findByRole('option', { name: 'Зварник' })).toBeEnabled();
        expect(screen.queryByRole('option', { name: /Старший зварник/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('option', { name: /Директор/ })).not.toBeInTheDocument();
    });

    it('keeps a senior’s present post as a disabled row that says who changes it', async () => {
        renderForHr(senior);

        expect(
            await screen.findByRole('option', { name: `Старший зварник (${presentPostNote})` }),
        ).toBeDisabled();
        expect(screen.getByRole('option', { name: 'Паяльщик' })).toBeEnabled();
        expect(screen.queryByRole('option', { name: /Директор/ })).not.toBeInTheDocument();
    });
});

/**
 * «Ж-11b» (P-239 D3): below full authority a date of «Оформлення» reaches back
 * a week at most, and nobody changes their own. The card reads both from the
 * server's row (`employment_earliest_since`, `employment_locked_reason`): the
 * floor is the field's `min` and a line under it; one's own card keeps the
 * controls on screen, disabled, with the sentence beside them.
 */
describe('PersonPageBody «Оформлення» for an HR-shaped reader («Ж-11b»)', () => {
    const FLOOR = '2026-12-11';
    const FLOOR_LINE = 'Не раніше ніж 11.12.2026. Давнішу дату ставить директор або програміст.';
    const OWN = 'Своє оформлення ніхто не змінює сам - це робить директор або програміст.';
    const REACH_BACK =
        'Це оформлення діє з 07.10.2026, давніше ніж 7 днів тому, тому таку зміну робить директор або програміст. Напишіть їм, що саме виправити.';
    const filed = {
        ...worker,
        employment_kind: 'official',
        employment_kind_since: '2026-10-07',
        employment_previous: { kind: 'unofficial', since: '2026-09-17' },
        employment_earliest_since: FLOOR,
        employment_locked_reason: null,
    } as StaffMember;
    let restore: () => void = () => undefined;

    beforeEach(() => {
        restore = lendShowPicker();
    });

    afterEach(() => restore());

    it('draws the floor as the calendar min and says it under the date', async () => {
        renderDossier({ worker: filed, canEditContacts: true });

        const field = await screen.findByLabelText('Офіційно з');
        expect(field.parentElement?.querySelector('input[type="date"]')).toHaveAttribute(
            'min',
            FLOOR,
        );
        expect(
            screen.getByText(`Дата з наказу чи договору. Не пізніше сьогодні. ${FLOOR_LINE}`),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Оформлення')).toBeEnabled();
        expect(screen.queryByText(OWN)).not.toBeInTheDocument();
    });

    it('draws no floor for full authority', async () => {
        renderDossier({
            worker: { ...filed, employment_earliest_since: null },
            canEditContacts: true,
        });

        const field = await screen.findByLabelText('Офіційно з');
        expect(field.parentElement?.querySelector('input[type="date"]')).not.toHaveAttribute('min');
        expect(screen.queryByText(FLOOR_LINE, { exact: false })).not.toBeInTheDocument();
    });

    it('keeps one own «Оформлення» on screen, disabled, with the sentence beside it', async () => {
        renderDossier({
            worker: { ...filed, employment_locked_reason: OWN },
            canEditContacts: true,
        });

        expect(await screen.findByLabelText('Оформлення')).toBeDisabled();
        expect(screen.getByLabelText('Офіційно з')).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Скасувати останню зміну' })).toBeDisabled();
        expect(screen.getByText(OWN)).toBeInTheDocument();
    });

    it('keeps a refused date in the field and says the server sentence', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new ApiError(403, { detail: REACH_BACK }),
        );
        renderDossier({ worker: filed, canEditContacts: true });

        enterDay(await screen.findByLabelText('Офіційно з'), '2026-12-15');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText(REACH_BACK)).toBeInTheDocument();
        expect(screen.getByLabelText('Офіційно з')).toHaveValue(typedDay('2026-12-15'));
        expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
    });

    it('takes the lock from the block a save answers', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({
            status: 'success',
            data: {
                rights_reset: null,
                employment: {
                    employment_kind: 'official',
                    employment_kind_since: '2026-10-07',
                    employment_previous: { kind: 'unofficial', since: '2026-09-17' },
                    employment_earliest_since: FLOOR,
                    employment_locked_reason: OWN,
                },
            },
        });
        renderDossier({ worker: filed, canEditContacts: true });

        await changeCode('042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByText(OWN)).toBeInTheDocument();
        expect(screen.getByLabelText('Оформлення')).toBeDisabled();
    });
});
