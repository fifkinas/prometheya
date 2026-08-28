import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { adminApi, type PhotoCrop, type StaffMember } from '@/api/admin.api';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { useConfirm, useToast, type SelectOption } from '@/components/ui';
import { workerPhotoSourceUrl } from '@/api/workerPhotos.api';
import { postRoleConfirm } from '@/features/staff/postRolePrompt';
import {
    emailError,
    firstError,
    normalizePhone,
    phoneError,
    uniqueCodeError,
} from '@/lib/validators';
import {
    draftFromRecord,
    type OverrideDraft,
} from '@/features/control-panel/sections/dossier/attendance.utils';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import {
    FULL_AUTHORITY_RANK,
    MANAGEMENT_SPECIALIZATIONS,
    SYSTEM_ROLE_LABELS,
    SYSTEM_ROLE_ORDER,
    SYSTEM_ROLE_RANK,
    UNORDERED_ROLE,
    canAssignRank,
    canManageRank,
    getRoleLabel,
    normalizeRoleKey,
} from '@/lib/roles';

export interface WorkerDossierParams {
    /** The subject as the roster currently has them — snapshotted on mount. */
    worker: StaffMember;
    /**
     * Whether the viewer holds `assign_roles` — may put a named bundle on this
     * person, and may therefore read the list of bundles to choose from.
     *
     * Split from `canGrantElite` on 27.08.2026. They were one flag because one
     * right, manage_system, used to answer both questions; the HR manager now
     * holds the second without the first, and conflating them would have given
     * her the audit log and the printer registry to get her a Select.
     */
    canAssignRoles: boolean;
    /**
     * Whether the viewer holds `register_workers` — the right the contacts
     * endpoint is itself gated on. Without it the block is not drawn: a control
     * that is absent before the click beats a 403 after it.
     */
    canEditContacts: boolean;
    /** The viewer's own payroll number — a dossier may be their own. */
    viewerCode: string | null;
    /** The viewer's own system role: it decides which roles may be handed out. */
    viewerRole: string;
    liveAttendance: LiveAttendanceRow[];
    /** The day the panel is showing — a reset and an override act on it. */
    attDate: string;
    loadData: () => void;
    /** What "the dossier is finished with this person" means to the caller. */
    onClose: () => void;
    /**
     * Whether a successful «Зберегти» also means «finished with this person».
     *
     * True for the dialog: a modal that stays open over a save that worked is
     * a modal somebody has to dismiss twice. False for «Люди», where the card
     * IS the page — closing it there deselects the person and throws the
     * reader back to «Оберіть людину», which is what the owner reported as
     * «карточка пропадає после сохранения» (27.08.2026). The other exits —
     * archiving, deleting, a role change that revokes the session — close in
     * both, because after those the person on screen is no longer the person
     * in the list.
     */
    closeOnSave?: boolean;
}

/**
 * Everything the dossier knows about one person, minus how it is drawn.
 *
 * A modal and a section of a page are two frames around the same subject, and
 * the rules inside — which bundles this viewer may hand out, what a save
 * actually sends, whether the person is their own dossier — must not be
 * decided twice. They are decided here, once, and both frames render the
 * answers. The `dossier/` components take those answers as props for the same
 * reason: a presentational file cannot grow a second opinion.
 *
 * Two things are snapshots on purpose and stay that way. `useDirectorData`
 * refetches every 120 s (invariant 24) and on every notify_dashboard push —
 * that is, on every mark any foreman in the shop makes — so a live subject
 * re-rendered the whole dossier under the reader's hands, and live marks
 * overwrote a half-typed correction mid-edit. «Оновити» is the way to fresh
 * data.
 */
export function useWorkerDossier({
    worker: liveWorker,
    canAssignRoles,
    canEditContacts,
    viewerCode,
    viewerRole,
    liveAttendance,
    attDate,
    loadData,
    onClose,
    closeOnSave = true,
}: WorkerDossierParams) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // Up only while the actor's own role change settles: the server has already
    // swapped the session cookie, and the panel is re-reading itself under the
    // new rights. See the role mutation below.
    const [isRefreshingSession, setIsRefreshingSession] = useState(false);
    // Whether the «Змінити пароль» form is up. It asks for the person's current
    // password, so it is a thing the two of them do together at one screen —
    // not a step the dossier can complete on its own.
    const [passwordFormOpen, setPasswordFormOpen] = useState(false);
    // A SNAPSHOT of the subject, for the same reason the marks below are one.
    // MainTab derives this prop from useDirectorData, which refetches every
    // 120 s (invariant 24) AND on every notify_dashboard("attendance") — that
    // is, on every mark any foreman in the shop makes. Each push handed this
    // modal a newly built object, and a thousand-line dossier re-rendered
    // whole, over a full-screen blur. «Оновити» pulls the current copy.
    const [worker, setWorker] = useState(liveWorker);
    const [editData, setEditData] = useState<StaffMember>({
        ...worker,
        specialization: normalizeRoleKey(worker.specialization),
    });
    const [modalError, setModalError] = useState<string | null>(null);
    // Collapsed by default, and that is the whole point of the section: the
    // post decides the rights, and the full ladder is only unfolded for the one
    // solderer who is also a foreman.
    const [showOtherRights, setShowOtherRights] = useState(false);

    // The assignable posts come from the server dictionary (owner decision
    // D-5), not the static list: the director adds and retires posts at
    // runtime, and the static list also carried management roles — which the
    // backend now refuses, so offering them here would only produce errors.
    const { data: dictionary = [] } = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: staffApi.getSpecializations,
        staleTime: 1000 * 60 * 60,
    });

    // The bundles as they are RIGHT NOW, not the map compiled into this build:
    // since batch 10 a director can add one from «Довідник посад», and a
    // dossier offering yesterday's list would refuse to hand out today's role.
    // Both queries stand behind `assign_roles`: GET /admin/roles moved to it in
    // the same change, and the posts dictionary is read here only to say what
    // the person's post would grant — which is a sentence about a bundle.
    const { data: rolesPayload } = useQuery({
        queryKey: staffKeys.systemRoles(),
        queryFn: staffApi.getSystemRoles,
        enabled: canAssignRoles,
        staleTime: 1000 * 60,
    });
    // For one field only: which «набір прав» the person's post hands out. The
    // manage view is the only one that carries it.
    const { data: postDictionary = [] } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
        enabled: canAssignRoles,
        staleTime: 1000 * 60,
    });
    // `null` means «ще не чіпали», so the field shows whatever the query last
    // answered. Seeding these from an effect instead would be a setState inside
    // an effect — a cascading render, and a half-typed number thrown away the
    // moment a refetch landed.
    const [phoneDraft, setPhoneDraft] = useState<string | null>(null);
    const [emailDraft, setEmailDraft] = useState<string | null>(null);

    // Read per dossier rather than off the roster, and not cached at all:
    // /admin/leaderboard is refetched every two minutes on every management
    // screen and the server keeps personal contacts out of it on purpose.
    const { data: contacts, isLoading: contactsLoading } = useQuery({
        queryKey: staffKeys.workerContacts(worker.id),
        queryFn: () => adminApi.getWorkerContacts(worker.id),
        enabled: canEditContacts,
        staleTime: 0,
        gcTime: 0,
    });

    // Held here rather than read back off the roster, for the same reason the
    // subject itself is a snapshot: `loadData()` decides when the roster comes
    // round again, and a face that appears two minutes after it was uploaded
    // reads as an upload that did not work.
    const [photoVersion, setPhotoVersion] = useState<number | null>(worker.photo_version ?? null);
    /**
     * The window the current photograph was cut at, once this session knows it.
     *
     * Undefined for a photograph that was already on the card when the dossier
     * opened: the roster carries the version and nothing else about the
     * picture, and the editor asks the source-frame route for the window it
     * does not have. Set here only so an upload and the crop that follows it
     * do not need a round trip in between.
     */
    const [photoCrop, setPhotoCrop] = useState<PhotoCrop | undefined>(undefined);
    /** Set by an upload, cleared by «Так» — see AvatarPicker's `crop` prop. */
    const [cropUnchecked, setCropUnchecked] = useState(false);

    const storedPhone = contacts?.phone ?? null;
    const storedEmail = contacts?.email ?? null;
    const phone = phoneDraft ?? storedPhone ?? '';
    const email = emailDraft ?? storedEmail ?? '';
    // Normalised on the way out and not while typing: rewriting the box under
    // somebody's cursor as they enter «066…» is a form fighting the person
    // filling it in. Empty stays null — «no phone» is an ordinary answer.
    const nextPhone = normalizePhone(phone) || null;
    const nextEmail = email.trim().toLowerCase() || null;
    // What is wrong with what is on screen right now, from `lib/validators.ts`
    // — the same rules the registration form and the server apply.
    const contactProblem = firstError(phoneError(phone), emailError(email));
    const identityProblem = uniqueCodeError(editData.unique_code ?? '');

    // Whether the post this person holds is a management code rather than a
    // trade — the case the owner asked about, «що означає тут директор».
    const currentIsManagement = MANAGEMENT_SPECIALIZATIONS.includes(editData.specialization);
    // Read from the FORM, not from the saved worker: the reason and the
    // deadline have to appear the moment a level is picked, before any save.
    // «Поза рейтингом» is not part of it — it is a separate axis, and the
    // server draws the same line: it keeps a name off one board, it does not
    // hide a person from the plant.
    const isStealthed = Boolean(editData.is_hidden || editData.is_hidden_from_status);

    const specOptions = useMemo(() => {
        const options: SelectOption[] = [
            { value: '', label: 'Без посади' },
            ...dictionary.map((s) => ({ value: s.value, label: s.label })),
        ];
        // A worker may hold a post the dictionary does not offer. It stays in
        // the list so the field shows what he actually holds and a rates-only
        // save round-trips it unchanged — the backend allows keeping the
        // current value and refuses only a NEW assignment, which is why the
        // option is disabled rather than absent.
        const current = editData.specialization;
        if (current && !options.some((o) => o.value === current)) {
            // Two unrelated things used to share the label «(не активна)»: a
            // post retired from the dictionary, and a management code that was
            // never in it and never can be. The first is a decision the
            // director made; the second is how the system is built.
            const why = MANAGEMENT_SPECIALIZATIONS.includes(current)
                ? 'керівна посада'
                : 'виведена з ужитку';
            options.push({
                value: current,
                label: `${getRoleLabel(current)} (${why})`,
                disabled: true,
            });
        }
        return options;
    }, [dictionary, editData.specialization]);

    // A SNAPSHOT, not a live view: the dashboard pushes a fresh liveAttendance
    // array every few seconds, and this modal used to reseed the correction
    // form from every push — the director's half-typed hours were overwritten
    // mid-edit, and the whole dossier subtree re-rendered each time. The marks
    // are captured once when the dossier opens; «Оновити» pulls the current
    // ones on demand. By id, not full_name — two workers sharing a name are
    // two people, and the dossier used to show one's marks under the other.
    const [activeAttRecord, setActiveAttRecord] = useState<LiveAttendanceRow | undefined>(() =>
        liveAttendance.find((la) => la.worker_id === worker.id),
    );
    // Lazy initializer, so the form is already filled on the very first render
    // — the effect this replaced left it empty until after the first paint.
    const [overrideData, setOverrideData] = useState<OverrideDraft | null>(() =>
        draftFromRecord(activeAttRecord),
    );

    // Closes over the latest liveAttendance prop, so a click reads whatever
    // the dashboard has pushed most recently. Reseeding the correction form
    // here is deliberate: the director asked for fresh data, edits included.
    const refreshMarks = () => {
        const next = liveAttendance.find((la) => la.worker_id === worker.id);
        setActiveAttRecord(next);
        setOverrideData(draftFromRecord(next));
        // The subject too: «Оновити» means "show me what the server has now",
        // and the dossier header carries the same live fields the roster does.
        setWorker(liveWorker);
    };

    const resetMutation = useMutation({
        mutationFn: () => directorApi.resetWorkerAttendance(worker.id, attDate),
        onSuccess: (res) => {
            toast.success(res.message || 'Явку скинуто');
            // The snapshot must not keep showing marks the server just
            // deleted — the outcome of a reset is known: an empty day.
            setActiveAttRecord(undefined);
            setOverrideData(null);
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            loadData();
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const handleResetAttendance = async () => {
        const ok = await confirm({
            title: 'Скинути явку?',
            message:
                `${worker.full_name}: усі відмітки за ${attDate} буде видалено у всіх бригадирів. ` +
                'Працівник стане невідміченим, доки бригадир не відмітить його заново — ' +
                'авто-явка не повернеться сама.',
            confirmLabel: 'Скинути явку',
            danger: true,
        });
        if (!ok) return;
        resetMutation.mutate();
    };

    const eliteMutation = useMutation({
        mutationFn: (next: boolean) => adminApi.setWorkerElite(worker.id, next),
        onSuccess: (_res, next) => {
            // The server agreed, so the switch shows the value it agreed to.
            // It used to wait for the roster to come back round and say it,
            // which is why it snapped back and forth; now that the subject is
            // a snapshot again, waiting would mean never moving at all.
            setWorker((prev) => ({ ...prev, is_elite: next }));
            // Silence was the other half of "the button does nothing": the
            // request went out, nothing said whether the server agreed, and the
            // switch snapped back when the fresh roster landed. This says out
            // loud what was granted, the way every other permission change in
            // this modal already does.
            toast.success(
                next ? 'Доступ до Панелі керування надано' : 'Доступ до Панелі керування скасовано',
            );
            // The dashboard key carries a date this modal does not know, so the
            // `all` prefix covers every date's copy of it.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    // The ladder comes from the server, and falls back to the map shipped in
    // this build — the same fallback core/role_registry.py keeps, for the same
    // reason: an unreadable list of bundles must not turn every dossier into a
    // read-only page. canManageRank/canAssignRank keep the rule itself in one
    // file: the Select offers only roles the server would accept, and the
    // section turns read-only when it would refuse. A director sees peers here
    // — «Директор» and «Керівник» are both on offer.
    const serverRoles = rolesPayload?.data ?? [];
    const roleLabelOf = (code: string) =>
        serverRoles.find((r) => r.role === code)?.label ?? SYSTEM_ROLE_LABELS[code] ?? code;
    const roleRankOf = (code: string) =>
        serverRoles.find((r) => r.role === code)?.rank ?? SYSTEM_ROLE_RANK[code] ?? 0;

    const viewerRank = roleRankOf(viewerRole);
    const targetRank = roleRankOf(worker.system_role);

    // Pay is a director's business and nobody else's. The endpoint behind this
    // form writes rates only for full authority, and /admin/leaderboard now
    // sends them only to full authority — so below that line the block would
    // draw four empty inputs that save nothing. Better it is not there.

    // Does this person's ROLE already open the panel? If it does, `is_elite`
    // is dead weight on them — security.py only consults it when the role has
    // not granted the right — and a switch that changes nothing must not be
    // drawn as though it does.
    const panelAccessFromRole = serverRoles
        .find((r) => r.role === worker.system_role)
        ?.permissions.some((p) => p.code === 'access_control_panel');

    // What the person's post hands out, and whether they are actually on it.
    // The post is read from the FORM: a director who has just picked another
    // post should see what that one grants before saving anything.
    const postBundleCode =
        postDictionary.find((s) => s.value === editData.specialization)?.default_role_code ?? null;
    const rightsMatchPost = postBundleCode !== null && postBundleCode === worker.system_role;

    // The one account nothing can remove, mirroring remove_worker's last guard.
    // It used to read `system_role === 'super_admin'`, which locked the delete
    // button on EVERY «Керівник» — the backend never went that far.
    const isFounder = worker.system_role === 'super_admin' && worker.id === 1;
    // Your own dossier. The server allows exactly one move on it — sideways
    // within your own rank — so the Select must offer exactly that and nothing
    // else. It used to offer the whole ladder and let the server say no, which
    // is how «Керівник» → «Директор», a swap between two equals, read as a
    // flat refusal (owner report, 19.08.2026).
    const isSelf = viewerCode !== null && worker.unique_code === viewerCode;
    const canChangeRole = canAssignRoles && canManageRank(viewerRank, targetRank);
    // Ordered explicitly, by the server's display_order. The list used to come
    // out in the order the keys of SYSTEM_ROLE_RANK were typed, which put
    // «Керівник» above «Директор» — they share a rank, so nothing was deciding
    // that but the source file.
    const roleOptions = (
        serverRoles.length > 0
            ? serverRoles.map((r) => ({
                  value: r.role,
                  label: r.label,
                  rank: r.rank,
                  order: r.display_order,
              }))
            : Object.entries(SYSTEM_ROLE_RANK).map(([value, rank]) => ({
                  value,
                  label: SYSTEM_ROLE_LABELS[value] ?? value,
                  rank,
                  order: SYSTEM_ROLE_ORDER[value] ?? UNORDERED_ROLE,
              }))
    )
        .filter((option) =>
            isSelf ? option.rank === viewerRank : canAssignRank(viewerRank, option.rank),
        )
        .sort((a, b) => a.order - b.order)
        .map(({ value, label }) => ({ value, label }));

    const roleMutation = useMutation({
        mutationFn: (newRole: string) => adminApi.updateWorkerRole(worker.id, newRole),
        onSuccess: async (res, newRole) => {
            // Read from the answer rather than from `isSelf`: only the server
            // knows whether it actually replaced the cookie, and guessing wrong
            // either parks the panel behind a curtain forever or drops the
            // actor onto a login form they did not need.
            if (res.session_refreshed) {
                setIsRefreshingSession(true);
                toast.success(`Роль змінено: ${roleLabelOf(newRole)}. Права оновлено.`);
                try {
                    // Every cached answer was read under the old role. The
                    // replacement cookie came back with THIS response, so these
                    // refetches already carry it — including the session query
                    // the management gate reads to decide what may be shown.
                    await queryClient.refetchQueries({ type: 'active' });
                } finally {
                    // finally, not after the await: a refetch that fails must
                    // not leave the plant staring at a curtain with no way out.
                    setIsRefreshingSession(false);
                }
                loadData();
                onClose();
                return;
            }
            toast.success(
                `Роль змінено: ${roleLabelOf(newRole)}. ` + 'Активну сесію користувача завершено.',
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            // The promotion left the person without a credential, and there is
            // nothing to do about it from here: the login form asks them for a
            // password of their own the next time they type their number. Said
            // out loud so nobody goes looking for the step that used to be here.
            if (res.needs_password) {
                toast.info(
                    `${shortenName(worker.full_name)} придумає собі пароль під час наступного входу — ` +
                        'достатньо ввести свій номер телефону на сторінці входу.',
                    9000,
                );
            }
            loadData();
            onClose();
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    // Two different acts, and the difference is whether the current password is
    // on the table. A change is consented to — the person typed their own
    // password into the same form — so their session survives it. A reset is
    // taken without them, which is why the server keeps it to «Керівник» and
    // «Програміст» and kills every session they hold.
    const changePasswordMutation = useMutation({
        mutationFn: (vars: { current: string; next: string }) =>
            adminApi.changeWorkerPassword(worker.id, vars.current, vars.next),
        onSuccess: () => {
            setPasswordFormOpen(false);
            toast.success(`Пароль змінено: ${shortenName(worker.full_name)}`);
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const resetPasswordMutation = useMutation({
        mutationFn: () => adminApi.resetWorkerPassword(worker.id),
        onSuccess: () => {
            toast.success(
                `Пароль скинуто. ${shortenName(worker.full_name)} придумає новий під час наступного входу.`,
                9000,
            );
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    // Roles whose holders sign in with a password. Read from the server's own
    // bundle list rather than a literal set here: `long_session` is editable
    // data, so a bundle the director created this morning has to warn about the
    // password the same way «Директор» does.
    const rolePayloadOf = (code: string) => serverRoles.find((r) => r.role === code);
    const signsInWithPassword = (code: string) => rolePayloadOf(code)?.long_session === true;

    const handleRoleChange = async (newRole: string) => {
        if (!newRole || newRole === worker.system_role) return;
        const promotedToPasswordRole =
            !isSelf && signsInWithPassword(newRole) && !signsInWithPassword(worker.system_role);
        const ok = await confirm({
            title: 'Змінити системну роль?',
            message:
                `${worker.full_name}: ` +
                `${roleLabelOf(worker.system_role)} → ${roleLabelOf(newRole)}. ` +
                (isSelf
                    ? 'Це ваш власний профіль — панель оновиться сама, виходити з акаунта не доведеться.'
                    : promotedToPasswordRole
                      ? 'Людина вийде з акаунта. Далі вона вводить свій номер на сторінці входу, ' +
                        'сама придумує пароль і підтверджує себе в Telegram-боті.'
                      : 'Активну сесію користувача буде завершено — увійти доведеться заново.'),
            confirmLabel: 'Змінити роль',
            danger: true,
        });
        if (!ok) return;
        roleMutation.mutate(newRole);
    };

    const handleResetPassword = async () => {
        const ok = await confirm({
            title: 'Скинути пароль?',
            message:
                `${worker.full_name} втратить пароль негайно, разом з усіма активними сесіями. ` +
                'Під час наступного входу за своїм номером людина побачить прохання придумати новий ' +
                'пароль. Робіть це лише тоді, коли пароль забуто або скомпрометовано.',
            confirmLabel: 'Скинути й завершити сесії',
            danger: true,
        });
        if (!ok) return;
        resetPasswordMutation.mutate();
    };

    // Save, delete and override are mutations rather than hand-rolled async
    // handlers for one reason: the buttons had no in-flight state, so a second
    // tap on a slow network sent the request again — and the override's
    // `finally { setIsOverriding(false) }` ran after `onClose()` had already
    // unmounted the modal.
    const saveMutation = useMutation({
        mutationFn: () =>
            adminApi.updateWorkerProfile(editData.id, {
                unique_code: editData.unique_code,
                specialization: editData.specialization || '',
                // Only when actually changed: an omitted flag means "leave it
                // alone", and only super_admin/director may send one at all —
                // an elite foreman's rates-only save must not trip the 403.
                ...(editData.is_hidden !== worker.is_hidden && {
                    is_hidden: editData.is_hidden || false,
                }),
                ...(Boolean(editData.is_hidden_from_status) !==
                    Boolean(worker.is_hidden_from_status) && {
                    is_hidden_from_status: editData.is_hidden_from_status || false,
                }),
                ...(Boolean(editData.show_in_status_when_hidden) !==
                    Boolean(worker.show_in_status_when_hidden) && {
                    show_in_status_when_hidden: editData.show_in_status_when_hidden || false,
                }),
                ...(Boolean(editData.is_hidden_from_rating) !==
                    Boolean(worker.is_hidden_from_rating) && {
                    is_hidden_from_rating: editData.is_hidden_from_rating || false,
                }),
                ...(Boolean(editData.can_mark_self) !== Boolean(worker.can_mark_self) && {
                    can_mark_self: editData.can_mark_self || false,
                }),
                // Sent whenever the person is (or is becoming) hidden, changed
                // or not: the server needs the reason in the payload to accept
                // a stealth it did not already have one for. Once nothing hides
                // them, both are omitted — the server clears them itself.
                ...(isStealthed && {
                    stealth_reason: editData.stealth_reason ?? '',
                    stealth_until: editData.stealth_until ?? null,
                }),
                // The one pair here that must NOT be sent the way the rates
                // are. An absent key means «не чіпати» and null means «стерти»
                // — the server tells them apart by pydantic's model_fields_set
                // — so a rates-only save by a second director would wipe the
                // phone the HR manager entered that morning. The comparison is
                // against what the SERVER said, which also covers the save sent
                // before the GET has answered: the field is empty, the stored
                // value is unknown, the two agree, and nothing goes.
                ...(nextPhone !== storedPhone && { phone: nextPhone }),
                ...(nextEmail !== storedEmail && { email: nextEmail }),
            }),
        onSuccess: async (res) => {
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerContacts(worker.id) });
            // Asked here, at the moment the post actually changed, and not
            // only by the button on «Права» that nobody opens after renaming
            // somebody's post (audit M-3). Yes goes through the ordinary role
            // change: same ladder checks, same session revocation, same line
            // in the journal.
            const suggestion = res.data?.role_suggestion;
            if (suggestion && (await confirm(postRoleConfirm(suggestion)))) {
                roleMutation.mutate(suggestion.role_code);
                return;
            }
            if (closeOnSave) onClose();
            loadData();
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    /**
     * The photograph is stored the moment it is chosen, not by «Зберегти».
     *
     * It has nothing to do with the payroll number or the rates beside it, and
     * a half-filled form must not hold a face hostage — nor should closing the
     * dossier without saving quietly throw one away.
     */
    const photoUploadMutation = useMutation({
        mutationFn: (file: File) => adminApi.uploadWorkerPhoto(worker.id, file),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            setCropUnchecked(true);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success(
                result.bg_removed ? 'Фото оновлено' : 'Фото збережено, але фон прибрати не вдалося',
            );
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    const photoRemoveMutation = useMutation({
        mutationFn: () => adminApi.deleteWorkerPhoto(worker.id),
        onSuccess: () => {
            setPhotoVersion(null);
            setPhotoCrop(undefined);
            setCropUnchecked(false);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success('Фото видалено');
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    const handleRemovePhoto = async () => {
        const ok = await confirm({
            title: 'Видалити фото?',
            message: `Замість обличчя ${worker.full_name} скрізь будуть ініціали. Можна завантажити нове будь-коли.`,
            confirmLabel: 'Так, видалити',
            danger: true,
        });
        if (ok) photoRemoveMutation.mutate();
    };

    const photoCropMutation = useMutation({
        mutationFn: (box: PhotoCrop) => adminApi.recropWorkerPhoto(worker.id, box),
        onSuccess: (result) => {
            setPhotoVersion(result.version);
            setPhotoCrop(result.crop);
            // The question has been answered by doing something about it.
            setCropUnchecked(false);
            setModalError(null);
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            loadData();
            toast.success('Кадр збережено');
        },
        onError: (e: Error) => setModalError(e.message || "Помилка з'єднання з сервером"),
    });

    const removeMutation = useMutation({
        mutationFn: (mode: 'archive' | 'delete') => foremanApi.deleteWorker(worker.id, mode),
        onSuccess: (res) => {
            onClose();
            void queryClient.invalidateQueries({ queryKey: directorKeys.archivedWorkers() });
            loadData();
            toast.success(
                res.data.mode === 'archive'
                    ? `${res.data.full_name} — в архіві. Номер ${res.data.unique_code} лишається за ним.`
                    : `${res.data.full_name} видалений. Номер ${res.data.unique_code} вільний.`,
            );
        },
        onError: (e: Error) => setModalError(e.message || 'Помилка сервера'),
    });

    const overrideMutation = useMutation({
        mutationFn: () => {
            if (!overrideData) throw new Error('Немає даних для перезапису');
            return directorApi.overrideDayAttendance(worker.id, attDate, {
                is_present: overrideData.is_present,
                hours: overrideData.is_present ? overrideData.hours || 0 : 0,
                minutes: overrideData.is_present ? overrideData.minutes || 0 : 0,
                absence_reason: overrideData.is_present
                    ? null
                    : overrideData.absence_reason || 'sick',
            });
        },
        onSuccess: (res) => {
            toast.success(res.message || 'Явку перезаписано в усіх бригадирів');
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            loadData();
            onClose();
        },
        onError: (e: Error) => setModalError(e.message || 'Помилка перезапису'),
    });

    const handleSaveWorker = () => {
        setModalError(null);
        // Refused here rather than by the server, because the fields are on
        // screen and the person can see which one is wrong. The server still
        // checks: the API is reachable without this dialog.
        const problem = firstError(identityProblem, contactProblem);
        if (problem) return setModalError(problem);
        saveMutation.mutate();
    };

    /**
     * The archive: the person stops being on every roster, and keeps their
     * number. Reversible from «Штат» → «Архів», which is why the confirmation
     * is calm and says so.
     */
    const handleArchiveWorker = async () => {
        setModalError(null);
        if (isFounder) return setModalError('Неможливо видалити найпершого Творця.');
        const ok = await confirm({
            title: `Перевести ${worker.full_name} в архів?`,
            message:
                `Зникне з явки, з ростера і з дошки в цеху. Табельний номер ` +
                `${worker.unique_code} лишається закріпленим за ним назавжди — ` +
                'нікому іншому його видати не можна. Явка та виробіток за минулі ' +
                'зміни залишаються у звітах і у зарплаті. Повернути можна у «Штат» → «Архів».',
            confirmLabel: 'Перевести в архів',
        });
        if (!ok) return;
        removeMutation.mutate('archive');
    };

    /** The other half of the owner's choice, and the one that cannot be undone. */
    const handleDeleteWorker = async () => {
        setModalError(null);
        if (isFounder) return setModalError('Неможливо видалити найпершого Творця.');
        const ok = await confirm({
            title: `Видалити ${worker.full_name} назавжди?`,
            message:
                'Явка та виробіток залишаться у звітах як «Видалений працівник», ' +
                `журнал друку зникне. Табельний номер ${worker.unique_code} ` +
                'звільниться і дістанеться наступному новачку. Дію не можна скасувати — ' +
                'якщо людина може повернутися, оберіть «В архів».',
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (!ok) return;
        removeMutation.mutate('delete');
    };

    const handleOverrideSubmit = () => {
        if (!overrideData) return;
        setModalError(null);
        overrideMutation.mutate();
    };

    // The durable change log: who reset or overrode this worker's days.
    // Survives the marks' deletion — that is its whole point.
    const { data: attHistory = [] } = useQuery({
        queryKey: directorKeys.attendanceHistory(worker.id),
        queryFn: () => directorApi.getAttendanceHistory(worker.id),
    });

    // Named for what the caller does with them rather than for the mutations
    // behind them: a frame should not have to know that «Зберегти» is a
    // `saveMutation` to know that it is in flight.
    return {
        worker,
        editData,
        setEditData,
        /** Merge a section's change back into the edit buffer. */
        patchEdit: (patch: Partial<StaffMember>) => setEditData((prev) => ({ ...prev, ...patch })),
        modalError,
        setModalError,
        isRefreshingSession,
        specOptions,
        currentIsManagement,
        /** «Фото», ready to spread into DossierPhoto. */
        photo: {
            name: worker.full_name,
            version: photoVersion,
            isBusy: photoUploadMutation.isPending || photoRemoveMutation.isPending,
            onPick: (file: File) => photoUploadMutation.mutate(file),
            onRemove: () => void handleRemovePhoto(),
            awaitingCropCheck: cropUnchecked,
            onAcceptCrop: () => setCropUnchecked(false),
            crop:
                photoVersion === null
                    ? undefined
                    : {
                          sourceUrl: workerPhotoSourceUrl(worker.id, photoVersion),
                          current: photoCrop,
                          isSaving: photoCropMutation.isPending,
                          onSave: (box: PhotoCrop) => photoCropMutation.mutate(box),
                      },
        },

        /** «Контакти», ready to spread into DossierContacts. */
        contacts: {
            phone,
            email,
            phoneError: phoneError(phone),
            emailError: emailError(email),
            isLoading: contactsLoading,
            onPhoneChange: setPhoneDraft,
            onEmailChange: setEmailDraft,
        },
        /** What «ID-код» is wrong about, for the field to say so itself. */
        codeError: identityProblem,

        activeAttRecord,
        attHistory,
        overrideData,
        setOverrideData,
        refreshMarks,
        handleResetAttendance,
        isResetting: resetMutation.isPending,
        handleOverrideSubmit,
        isOverriding: overrideMutation.isPending,

        isSelf,
        canChangeRole,
        postBundleCode,
        rightsMatchPost,
        /** Whether the viewer may hand out the post's own bundle in particular. */
        canApplyPostBundle:
            postBundleCode !== null && canAssignRank(viewerRank, roleRankOf(postBundleCode)),
        roleLabelOf,
        roleOptions,
        showOtherRights,
        toggleOtherRights: () => setShowOtherRights((open) => !open),
        handleRoleChange,
        isChangingRole: roleMutation.isPending,
        /** Whether THIS person signs in with a password rather than a code. */
        signsInWithPassword: signsInWithPassword(worker.system_role),
        passwordFormOpen,
        openPasswordForm: () => setPasswordFormOpen(true),
        closePasswordForm: () => setPasswordFormOpen(false),
        changePassword: (current: string, next: string) =>
            changePasswordMutation.mutate({ current, next }),
        isChangingPassword: changePasswordMutation.isPending,
        /**
         * The emergency door, mirroring the rank the service enforces. Drawing
         * it for an HR manager would be a button that only ever answers 403.
         */
        canResetPassword: !isSelf && viewerRank >= FULL_AUTHORITY_RANK,
        handleResetPassword,
        isResettingPassword: resetPasswordMutation.isPending,
        panelAccessFromRole,
        setElite: (next: boolean) => eliteMutation.mutate(next),
        isSettingElite: eliteMutation.isPending,

        isFounder,
        handleSaveWorker,
        isSaving: saveMutation.isPending,
        handleArchiveWorker,
        handleDeleteWorker,
        /** Which removal is in flight, or null — the two buttons differ by it. */
        removingMode: removeMutation.isPending ? (removeMutation.variables ?? null) : null,
    };
}
