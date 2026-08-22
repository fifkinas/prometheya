import { useState, useMemo } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive, FileText, Save, Trash2 } from 'lucide-react';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi, type LiveAttendanceRow, type ShiftLiveStatus } from '@/api/director.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { directorKeys, staffKeys } from '@/api/queryKeys';
import {
    BlockingOverlay,
    Button,
    Input,
    Modal,
    Select,
    useConfirm,
    useToast,
    type SelectOption,
} from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import {
    draftFromRecord,
    type OverrideDraft,
} from '@/features/control-panel/sections/dossier/attendance.utils';
import DossierAttendance from '@/features/control-panel/sections/dossier/DossierAttendance';
import DossierFinances from '@/features/control-panel/sections/dossier/DossierFinances';
import DossierPanelAccess from '@/features/control-panel/sections/dossier/DossierPanelAccess';
import DossierPasswordStep from '@/features/control-panel/sections/dossier/DossierPasswordStep';
import DossierRights from '@/features/control-panel/sections/dossier/DossierRights';
import DossierVisibility from '@/features/control-panel/sections/dossier/DossierVisibility';
import {
    MANAGEMENT_SPECIALIZATIONS,
    SYSTEM_ROLE_LABELS,
    FULL_AUTHORITY_RANK,
    SYSTEM_ROLE_ORDER,
    SYSTEM_ROLE_RANK,
    UNORDERED_ROLE,
    canAssignRank,
    canManageRank,
    getRoleLabel,
    normalizeRoleKey,
} from '@/lib/roles';

interface WorkerDossierModalProps {
    worker: StaffMember;
    /** Whether the viewer holds manage_system — only they may flip the elite switch. */
    canGrantElite: boolean;
    /**
     * Whether the viewer holds `override_attendance`.
     *
     * Correcting somebody else's day used to follow from being able to READ
     * the calendar, which every foreman can — so the two controls below were
     * drawn for a foreman who could then use them. The server refuses them now
     * (batch 19); this keeps the panel from offering a button that 403s.
     */
    canOverrideAttendance: boolean;
    /** The viewer's own payroll number — a dossier may be their own. */
    viewerCode: string | null;
    /** The viewer's own system role: it decides which roles the Select offers. */
    viewerRole: string;
    onClose: () => void;
    loadData: () => void;
    liveAttendance: LiveAttendanceRow[];
    liveShifts: ShiftLiveStatus[];
    /** The dashboard's selected date — «Скинути явку» acts on this day. */
    attDate: string;
}

export default function WorkerDossierModal({
    worker: liveWorker,
    canGrantElite,
    canOverrideAttendance,
    viewerCode,
    viewerRole,
    onClose,
    loadData,
    liveAttendance,
    attDate,
}: WorkerDossierModalProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // Up only while the actor's own role change settles: the server has already
    // swapped the session cookie, and the panel is re-reading itself under the
    // new rights. See the role mutation below.
    const [isRefreshingSession, setIsRefreshingSession] = useState(false);
    // The temporary password, from the moment the server generates it until
    // this modal closes. Held in state and nowhere else on purpose: it exists
    // in exactly one response, and re-reading it means issuing a new one.
    const [tempPassword, setTempPassword] = useState<string | null>(null);
    // Raised right after a promotion the person cannot yet use — they hold a
    // role that signs in with a password and have never had one.
    const [needsPassword, setNeedsPassword] = useState(false);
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
    // Both queries need manage_system, which is exactly what canGrantElite is.
    const { data: rolesPayload } = useQuery({
        queryKey: staffKeys.systemRoles(),
        queryFn: staffApi.getSystemRoles,
        enabled: canGrantElite,
        staleTime: 1000 * 60,
    });
    // For one field only: which «набір прав» the person's post hands out. The
    // manage view is the only one that carries it.
    const { data: postDictionary = [] } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
        enabled: canGrantElite,
        staleTime: 1000 * 60,
    });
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
    const canSeeRates = viewerRank >= FULL_AUTHORITY_RANK;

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
    const canChangeRole = canGrantElite && canManageRank(viewerRank, targetRank);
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
            // Half a promotion, and the half that is missing is the one that
            // decides whether the person can work tomorrow: they now sign in
            // with a password and have never had one. The modal stays open on
            // that step rather than closing on a success that is not one.
            if (res.needs_password) {
                setWorker((prev) => ({ ...prev, system_role: newRole }));
                setNeedsPassword(true);
                return;
            }
            loadData();
            onClose();
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const passwordMutation = useMutation({
        mutationFn: () => adminApi.issueTempPassword(worker.id),
        onSuccess: (res) => {
            setNeedsPassword(false);
            setTempPassword(res.temp_password);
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
                      ? 'Людина вийде з акаунта. Для входу їй знадобиться тимчасовий пароль ' +
                        '(видасте наступним кроком) і Telegram-бот.'
                      : 'Активну сесію користувача буде завершено — увійти доведеться заново.'),
            confirmLabel: 'Змінити роль',
            danger: true,
        });
        if (!ok) return;
        roleMutation.mutate(newRole);
    };

    const handleIssuePassword = async () => {
        const ok = await confirm({
            title: 'Видати тимчасовий пароль?',
            message:
                `${worker.full_name} отримає новий пароль, а старий (якщо був) перестане діяти. ` +
                'Активну сесію буде завершено. Пароль показуємо один раз — передайте його особисто.',
            confirmLabel: 'Видати пароль',
            danger: true,
        });
        if (!ok) return;
        passwordMutation.mutate();
    };

    // Leaving the password step is what finally closes the dossier: the role
    // change landed a while ago, and the roster behind it is stale until the
    // reload the normal success path would have done.
    const closePasswordStep = () => {
        setTempPassword(null);
        setNeedsPassword(false);
        loadData();
        onClose();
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
                hourly_rate: editData.hourly_rate || 0,
                rate_solder: editData.rate_solder || 0,
                rate_weld: editData.rate_weld || 0,
                rate_assemble: editData.rate_assemble || 0,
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
            }),
        onSuccess: () => {
            onClose();
            loadData();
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

    // Three buttons rather than two, because «прибрати людину» is two different
    // acts and the owner asked for the choice at the moment of pressing
    // (20.08.2026). The archive is the calm one and sits in the middle; the
    // irreversible one keeps its red and its place at the edge.
    const footer = (
        <div className="flex w-full gap-3">
            <Button
                variant="primary"
                className="flex-[2]"
                onClick={handleSaveWorker}
                isLoading={saveMutation.isPending}
                disabled={removeMutation.isPending}
            >
                <Save size={16} aria-hidden="true" />
                Зберегти
            </Button>
            <Button
                variant="secondary"
                className="flex-1"
                disabled={isFounder || saveMutation.isPending}
                isLoading={removeMutation.isPending && removeMutation.variables === 'archive'}
                onClick={handleArchiveWorker}
            >
                <Archive size={16} aria-hidden="true" />В архів
            </Button>
            <Button
                variant="danger"
                className="flex-1"
                disabled={isFounder || saveMutation.isPending}
                isLoading={removeMutation.isPending && removeMutation.variables === 'delete'}
                onClick={handleDeleteWorker}
            >
                {isFounder ? (
                    'Творець'
                ) : (
                    <>
                        <Trash2 size={16} aria-hidden="true" />
                        Видалити
                    </>
                )}
            </Button>
        </div>
    );

    if (isRefreshingSession) {
        return (
            <BlockingOverlay
                label="Оновлюємо ваші права…"
                hint="Роль змінено. Панель перечитує дані — це займе кілька секунд."
            />
        );
    }

    // The password half of a promotion. Its own screen rather than a section
    // buried in the dossier, because until it is done the promotion does not
    // work: the person holds a role that signs in with a password and has none.
    if (needsPassword || tempPassword) {
        return (
            <DossierPasswordStep
                fullName={worker.full_name}
                tempPassword={tempPassword}
                onIssue={() => void handleIssuePassword()}
                isIssuing={passwordMutation.isPending}
                onClose={closePasswordStep}
            />
        );
    }

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            className="max-w-[500px]"
            title={
                <span className="inline-flex items-center gap-2">
                    <FileText size={16} aria-hidden="true" />
                    Досьє: <span className="text-accent-text">{shortenName(worker.full_name)}</span>
                </span>
            }
            footer={footer}
        >
            {modalError && (
                <div
                    role="alert"
                    className="bg-danger/15 text-danger p-3 rounded-md mb-4 border border-danger/30 text-sm font-semibold"
                >
                    {modalError}
                </div>
            )}

            <div className="grid grid-cols-2 gap-4 mb-6">
                <Input
                    label="ID-код"
                    inputSize="sm"
                    className="font-semibold"
                    value={editData.unique_code}
                    onChange={(e) => setEditData({ ...editData, unique_code: e.target.value })}
                />
                <Select
                    label="Посада"
                    selectSize="sm"
                    className="font-semibold"
                    options={specOptions}
                    // Answers the question the label used to raise instead of
                    // settle: the post is not broken, it is a management one,
                    // and management is granted below — not from this list.
                    // Spread, not `hint={... : undefined}` — the tsconfig sets
                    // exactOptionalPropertyTypes, so an explicit undefined is
                    // not the same as an absent prop.
                    {...(currentIsManagement && {
                        hint: 'Керівну посаду призначає системна роль, а не довідник',
                    })}
                    value={editData.specialization || ''}
                    onChange={(e) => setEditData({ ...editData, specialization: e.target.value })}
                />
            </div>

            <DossierAttendance
                record={activeAttRecord}
                history={attHistory}
                attDate={attDate}
                canOverride={canOverrideAttendance}
                onRefresh={refreshMarks}
                onReset={() => void handleResetAttendance()}
                isResetting={resetMutation.isPending}
                draft={overrideData}
                setDraft={setOverrideData}
                onSubmitOverride={handleOverrideSubmit}
                isSubmitting={overrideMutation.isPending}
            />

            {canSeeRates && (
                <DossierFinances
                    form={editData}
                    onChange={(patch) => setEditData((prev) => ({ ...prev, ...patch }))}
                />
            )}

            {canGrantElite && (
                <DossierVisibility
                    form={editData}
                    onChange={(patch) => setEditData((prev) => ({ ...prev, ...patch }))}
                />
            )}

            {canGrantElite && (
                <DossierRights
                    roleCode={worker.system_role}
                    formSpecialization={editData.specialization}
                    isSelf={isSelf}
                    canChangeRole={canChangeRole}
                    postBundleCode={postBundleCode}
                    rightsMatchPost={rightsMatchPost}
                    canApplyPostBundle={
                        postBundleCode !== null &&
                        canAssignRank(viewerRank, roleRankOf(postBundleCode))
                    }
                    roleLabelOf={roleLabelOf}
                    roleOptions={roleOptions}
                    showOtherRights={showOtherRights}
                    onToggleOtherRights={() => setShowOtherRights((open) => !open)}
                    onRoleChange={(code) => void handleRoleChange(code)}
                    isRoleChanging={roleMutation.isPending}
                    signsInWithPassword={signsInWithPassword(worker.system_role)}
                    onIssuePassword={() => void handleIssuePassword()}
                    isIssuingPassword={passwordMutation.isPending}
                />
            )}

            {canGrantElite && (
                <DossierPanelAccess
                    roleCode={worker.system_role}
                    roleLabel={roleLabelOf(worker.system_role)}
                    isElite={Boolean(worker.is_elite)}
                    panelAccessFromRole={panelAccessFromRole}
                    onChange={(next) => eliteMutation.mutate(next)}
                    isPending={eliteMutation.isPending}
                />
            )}
        </Modal>
    );
}
