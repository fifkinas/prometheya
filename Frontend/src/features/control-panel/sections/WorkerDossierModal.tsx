import { useState, useMemo } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
    AlertTriangle,
    Archive,
    ChevronDown,
    ChevronUp,
    Eraser,
    EyeOff,
    FileText,
    KeyRound,
    RefreshCw,
    Save,
    ShieldCheck,
    Trash2,
    UserCog,
    Wallet,
} from 'lucide-react';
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
    Switch,
    useConfirm,
    useToast,
    type SelectOption,
} from '@/components/ui';
import {
    REASON_LABELS,
    formatTime,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
import { todayLocalISO } from '@/lib/date';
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

/** The absence-reason options, from the de-emoji'd REASON_LABELS. */
const REASON_OPTIONS = (['sick', 'vacation', 'personal', 'truancy'] as const).map((value) => ({
    value,
    label: REASON_LABELS[value] ?? value,
}));

/** The attendance mark being rewritten by the director — for every foreman. */
interface OverrideDraft {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string;
}

/**
 * The most recent mark, in editable form.
 *
 * `marks[0]` is deliberate: the board is ordered newest-first, so a correction
 * starts from what the last foreman entered, not the first.
 */
function draftFromRecord(record: LiveAttendanceRow | undefined): OverrideDraft | null {
    const mark = record?.marks[0];
    if (!mark) return null;
    return {
        is_present: mark.is_present,
        hours: mark.hours,
        minutes: mark.minutes,
        absence_reason: mark.absence_reason || '',
    };
}

/** «05.08 14:30» from the entry's ISO timestamp — compact, dossier-style. */
function formatHistoryStamp(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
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
    const [editData, setEditData] = useState({
        ...worker,
        specialization: normalizeRoleKey(worker.specialization),
    });
    const [showPersonalRates, setShowPersonalRates] = useState(false);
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
            <Modal
                isOpen
                onClose={closePasswordStep}
                size="sm"
                title={
                    <span className="inline-flex items-center gap-2">
                        <KeyRound size={16} aria-hidden="true" />
                        Пароль для входу
                    </span>
                }
            >
                {tempPassword ? (
                    <div className="flex flex-col gap-5">
                        <p className="text-sm leading-relaxed text-ink-muted">
                            Тимчасовий пароль для{' '}
                            <span className="font-semibold text-ink">{worker.full_name}</span>.
                            Продиктуйте його особисто — на екрані він більше не з’явиться.
                        </p>
                        <code className="block rounded-md border border-line bg-canvas px-4 py-4 text-center font-mono text-3xl tracking-[0.3em] text-accent-text select-all">
                            {tempPassword}
                        </code>
                        <div className="rounded-lg border border-line bg-surface-raised p-4 text-sm leading-relaxed text-ink-muted">
                            <p className="mb-2 font-semibold text-ink">Що робить людина далі</p>
                            <ol className="list-decimal space-y-1 pl-5">
                                <li>Відкриває сайт і вводить свій номер телефону.</li>
                                <li>Система сама запитає пароль — вводить цей.</li>
                                <li>Прив’язує Telegram-бота — без нього вхід не завершиться.</li>
                                <li>Придумує власний пароль: цей діє лише до першого входу.</li>
                            </ol>
                        </div>
                        <Button onClick={closePasswordStep}>Готово</Button>
                    </div>
                ) : (
                    <div className="flex flex-col gap-5">
                        <p className="text-sm leading-relaxed text-ink-muted">
                            <span className="font-semibold text-ink">{worker.full_name}</span> тепер
                            входить за паролем, але пароля ще не має. Без нього людина не зайде в
                            акаунт і не прив’яже Telegram — бот теж питає пароль.
                        </p>
                        <Button
                            onClick={() => void handleIssuePassword()}
                            isLoading={passwordMutation.isPending}
                        >
                            <KeyRound size={16} aria-hidden="true" />
                            Видати тимчасовий пароль
                        </Button>
                        <Button variant="ghost" onClick={closePasswordStep}>
                            Пізніше
                        </Button>
                    </div>
                )}
            </Modal>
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

            {/* ATTENDANCE HISTORY */}
            <div className="bg-surface p-4 rounded-lg border border-surface-hover mb-6 shadow-inner">
                <div className="mb-3 flex items-center justify-between gap-2">
                    <span className="overline">Історія відміток (Сьогодні)</span>
                    {/* The dossier shows a snapshot from when it opened; this
                        pulls the marks the dashboard holds right now. */}
                    <Button variant="ghost" size="sm" onClick={refreshMarks}>
                        <RefreshCw size={14} aria-hidden="true" />
                        Оновити
                    </Button>
                </div>
                {/* The merge no longer picks whoever submitted last — it takes
                    the smallest figure on the table (owner decision, 18.08.2026).
                    That is right far more often than not, but it is silent, so
                    the disagreement itself has to be loud: the day to fix it is
                    today, not when the report is already out. */}
                {activeAttRecord?.has_conflict && (
                    <div className="mb-3 flex items-start gap-2 rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-xs font-semibold text-danger">
                        <AlertTriangle size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
                        <span>
                            Бригадири не згодні. У звіт піде найменший результат — якщо це не те, що
                            потрібно, перезапишіть явку нижче.
                        </span>
                    </div>
                )}
                {activeAttRecord && activeAttRecord.marks.length > 0 ? (
                    <div className="flex flex-col gap-2">
                        {activeAttRecord.marks.map((m) => {
                            const reasonKey = m.absence_reason || 'truancy';
                            let absColor = 'border-danger text-danger';
                            if (reasonKey === 'sick') absColor = 'border-info text-info';
                            else if (reasonKey === 'vacation')
                                absColor = 'border-success text-success';
                            else if (reasonKey === 'personal')
                                absColor = 'border-accent text-accent-text';

                            const b = m.is_present
                                ? {
                                      classes: 'border-success text-success',
                                      text: `Є (${formatTime(m.hours, m.minutes)})`,
                                  }
                                : { classes: absColor, text: REASON_LABELS[reasonKey] || 'Прогул' };

                            return (
                                // One attendance row per foreman, so att_id is the stable key.
                                <div
                                    key={m.att_id}
                                    className={`bg-canvas px-4 py-2.5 rounded-md border-l-4 ${b.classes}`}
                                >
                                    <div className="flex justify-between items-center gap-2">
                                        <span className="min-w-0 truncate text-ink-muted text-sm font-semibold">
                                            {shortenName(m.foreman)}
                                        </span>
                                        <span className="shrink-0 whitespace-nowrap font-semibold text-sm">
                                            {b.text}
                                        </span>
                                    </div>
                                    {m.comment && (
                                        <div className="mt-1 text-xs text-ink-muted">
                                            💬 {m.comment}
                                        </div>
                                    )}
                                    {/* «Перезаписати явку» used to look like it
                                        did nothing: the tablet's next autosave
                                        overwrote the mark within seconds and
                                        the screen said nothing about it. The
                                        mark is now immune, and this is where
                                        that is visible. */}
                                    {m.locked_at && (
                                        <div className="mt-1 text-xs font-semibold text-accent-text">
                                            🔒 Закріплено керівництвом{' '}
                                            {formatHistoryStamp(m.locked_at)} — бригадири більше не
                                            перезапишуть
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                ) : (
                    <div className="text-ink-subtle text-sm font-semibold italic text-center py-2">
                        Ніхто з бригадирів ще не відмітив працівника.
                    </div>
                )}
                {/* Offered whether there are marks or none — even an unmarked
                    day gets a tombstone, so the «авто-явка» cannot re-add the
                    person — but only to whoever may actually erase a day. */}
                {canOverrideAttendance && (
                    <Button
                        variant="outline"
                        size="sm"
                        className="mt-3 w-full"
                        onClick={() => void handleResetAttendance()}
                        isLoading={resetMutation.isPending}
                    >
                        <Eraser size={14} aria-hidden="true" />
                        Скинути явку за {attDate}
                    </Button>
                )}
            </div>

            {/* CHANGE LOG — the worker-keyed history that survives the marks
                being deleted: every reset and override names its actor, so
                the director on duty is always findable. */}
            {attHistory.length > 0 && (
                <div className="bg-surface p-4 rounded-lg border border-surface-hover mb-6 shadow-inner">
                    <span className="overline mb-3 block">Історія змін явки</span>
                    <div className="flex flex-col gap-2">
                        {attHistory.map((entry) => (
                            <div
                                key={entry.id}
                                className="bg-canvas px-4 py-2.5 rounded-md border-l-4 border-accent/60"
                            >
                                <div className="flex justify-between items-center gap-2">
                                    <span className="min-w-0 truncate text-sm font-semibold">
                                        {shortenName(entry.actor_name)}
                                    </span>
                                    <span className="text-xs text-ink-muted font-semibold shrink-0">
                                        {formatHistoryStamp(entry.created_at)}
                                    </span>
                                </div>
                                <div className="text-sm text-ink-muted mt-0.5">{entry.details}</div>
                            </div>
                        ))}
                    </div>
                </div>
            )}

            {/* ATTENDANCE CORRECTION — writes into EVERY foreman's shift */}
            {canOverrideAttendance && overrideData && (
                <div className="bg-accent/5 p-5 rounded-lg border border-accent/30 mb-6">
                    <span className="overline mb-4 block">Корекція явки (всі бригадири)</span>

                    <div className="flex gap-3 mb-4">
                        <Button
                            variant={overrideData.is_present ? 'success' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={overrideData.is_present}
                            onClick={() =>
                                setOverrideData({
                                    ...overrideData,
                                    is_present: true,
                                    absence_reason: '',
                                })
                            }
                        >
                            Присутній
                        </Button>
                        <Button
                            variant={!overrideData.is_present ? 'danger' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={!overrideData.is_present}
                            onClick={() =>
                                setOverrideData({
                                    ...overrideData,
                                    is_present: false,
                                    hours: 0,
                                    minutes: 0,
                                })
                            }
                        >
                            Відсутній
                        </Button>
                    </div>

                    {overrideData.is_present ? (
                        <div className="flex gap-3">
                            <Input
                                label="Годин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={overrideData.hours === 0 ? '' : overrideData.hours}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        hours: Number(e.target.value),
                                    })
                                }
                            />
                            <Input
                                label="Хвилин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={overrideData.minutes === 0 ? '' : overrideData.minutes}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        minutes: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                    ) : (
                        <div className="mt-2">
                            <Select
                                label="Причина відсутності:"
                                selectSize="sm"
                                className="font-semibold"
                                options={REASON_OPTIONS}
                                value={overrideData.absence_reason || 'sick'}
                                onChange={(e) =>
                                    setOverrideData({
                                        ...overrideData,
                                        absence_reason: e.target.value,
                                    })
                                }
                            />
                        </div>
                    )}

                    <Button
                        variant="outline"
                        className="mt-5 w-full"
                        onClick={handleOverrideSubmit}
                        isLoading={overrideMutation.isPending}
                    >
                        Перезаписати явку в усіх бригадирів
                    </Button>
                </div>
            )}

            {/* FINANCES */}
            {canSeeRates && (
                <div className="bg-canvas p-4 rounded-lg border border-surface-hover mb-6">
                    {/* A real button, not a <div onClick>: this is a disclosure block,
                        and without aria-expanded a screen reader does not say whether it
                        is open, while the keyboard cannot reach it at all. */}
                    <button
                        type="button"
                        aria-expanded={showPersonalRates}
                        onClick={() => setShowPersonalRates(!showPersonalRates)}
                        className="flex w-full select-none items-center justify-between gap-2 rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    >
                        <span className="overline inline-flex min-w-0 items-center gap-2">
                            <Wallet size={16} aria-hidden="true" className="shrink-0" />
                            Персональні фінанси (грн)
                        </span>
                        {showPersonalRates ? (
                            <ChevronUp
                                size={16}
                                aria-hidden="true"
                                className="shrink-0 text-ink-muted"
                            />
                        ) : (
                            <ChevronDown
                                size={16}
                                aria-hidden="true"
                                className="shrink-0 text-ink-muted"
                            />
                        )}
                    </button>
                    {showPersonalRates && (
                        <div className="grid grid-cols-2 gap-3 mt-4 pt-4 border-t border-surface-hover">
                            <Input
                                label="Годинна ставка:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={editData.hourly_rate ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        hourly_rate: Number(e.target.value),
                                    })
                                }
                            />
                            <Input
                                label="За 1 паяння:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={editData.rate_solder ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        rate_solder: Number(e.target.value),
                                    })
                                }
                            />
                            <Input
                                label="За 1 зварювання:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={editData.rate_weld ?? 0}
                                onChange={(e) =>
                                    setEditData({ ...editData, rate_weld: Number(e.target.value) })
                                }
                            />
                            <Input
                                label="За 1 Збірку:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={editData.rate_assemble ?? 0}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        rate_assemble: Number(e.target.value),
                                    })
                                }
                            />
                        </div>
                    )}
                </div>
            )}

            {/* STEALTH MODE — three levels (owner decision, 2026-08). Rendered
                only for viewers who can actually persist it: the backend
                accepts the flags from super_admin and director alone, and an
                elite foreman saving the dossier must not trip a 403. */}
            {canGrantElite && (
                <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
                    <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                        <EyeOff size={16} aria-hidden="true" />
                        Видимість (стелс-режим)
                    </span>
                    <Select
                        value={
                            editData.is_hidden
                                ? editData.show_in_status_when_hidden
                                    ? 'status_only'
                                    : 'full'
                                : editData.is_hidden_from_status
                                  ? 'status'
                                  : ''
                        }
                        onChange={(e) =>
                            setEditData({
                                ...editData,
                                // Level 2 is level 3 plus the carve-out flag, so
                                // both stealth-2 and stealth-3 set is_hidden.
                                is_hidden:
                                    e.target.value === 'full' || e.target.value === 'status_only',
                                is_hidden_from_status: e.target.value === 'status',
                                show_in_status_when_hidden: e.target.value === 'status_only',
                            })
                        }
                        // Ordered and numbered by how much they hide — the owner
                        // read the old list as a ladder and it did not climb:
                        // «Стелс 2» hid more than «Стелс 3». The values behind
                        // them are unchanged; only the numbers and the order are.
                        options={[
                            { value: '', label: 'Видимий усім' },
                            {
                                value: 'status',
                                label: 'Стелс 1 — прихований зі «Статусів бригадирів»',
                            },
                            {
                                value: 'status_only',
                                label: 'Стелс 2 — прихований скрізь, крім «Статусів бригадирів»',
                            },
                            {
                                value: 'full',
                                label: 'Стелс 3 — повний стелс (табелі, рейтинг, розсилки, ТВ)',
                            },
                        ]}
                    />
                    <p className="mt-2 text-xs text-ink-muted">
                        Кожен наступний рівень ховає більше. Стелс 1: людина лишається у табелях і
                        звітах, але зникає з панелі «Статуси бригадирів». Стелс 2: зникає всюди,
                        крім «Статусів бригадирів»; явка її зміни потрапляє у звіти, її власне
                        прізвище — ні. Стелс 3: зникає всюди — її неможливо відмітити.
                    </p>

                    {/* The paperwork appears only when there is something to
                        explain. The reason stopped being mandatory in batch 13
                        («причина в стелсе НЕ ДОЛЖНА БЫТЬ ОБЯЗАТЕЛЬНОЙ»): the
                        author and the moment are recorded either way. */}
                    {isStealthed && (
                        <div className="mt-4 flex flex-col gap-3 border-t border-line-strong pt-4">
                            <Input
                                label="Причина (необов'язково):"
                                inputSize="sm"
                                maxLength={300}
                                placeholder="Напр.: перевірка служби безпеки"
                                value={editData.stealth_reason ?? ''}
                                onChange={(e) =>
                                    setEditData({ ...editData, stealth_reason: e.target.value })
                                }
                            />
                            <Input
                                label="Стелс до дати (порожньо — безстроково):"
                                type="date"
                                inputSize="sm"
                                min={todayLocalISO()}
                                value={editData.stealth_until ?? ''}
                                // '' is how a date input says "cleared", and the
                                // server needs that as null, not as an empty
                                // string it would try to parse.
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        stealth_until: e.target.value || null,
                                    })
                                }
                            />
                            <p className="text-xs text-ink-muted">
                                Наступного дня після вказаної дати стелс знімається сам, а вам
                                прийде повідомлення в Telegram.
                            </p>
                        </div>
                    )}

                    {/* A separate axis, not a fourth level: the person stays in
                        every roster, timesheet and export — only the TV board
                        in the shop loses the name. */}
                    <Switch
                        checked={Boolean(editData.is_hidden_from_rating)}
                        onChange={(next) =>
                            setEditData({ ...editData, is_hidden_from_rating: next })
                        }
                        label="Поза рейтингом"
                        description="Не показувати на цеховому ТВ-табло. У табелях, зарплаті та явці людина лишається"
                        className="mt-4 border-t border-line-strong pt-4"
                    />

                    {/* Also not a stealth level, and the only switch here whose
                        subject is the person themselves: it decides whether
                        they are in their OWN attendance list. Off by default,
                        which is what the plant already ran on — a foreman's
                        presence is written when he submits the shift, and
                        above him nobody is ticked in at all. The owner,
                        22.08.2026: «нужно добавить опцию в досье, может ли он себя отмечать». */}
                    <Switch
                        checked={Boolean(editData.can_mark_self)}
                        onChange={(next) => setEditData({ ...editData, can_mark_self: next })}
                        label="Може відмічати себе"
                        description="Показувати людину в її власному списку явки. Зазвичай не потрібно: відмітка ставиться сама, коли вона здає звіт"
                        className="mt-4 border-t border-line-strong pt-4"
                    />
                </div>
            )}

            {/* SYSTEM ROLE — access rights, not the trade, and normally not a
                decision at all: the post carries a «набір прав» and the person
                wears it. The full ladder is one click away for the one solderer
                who is also a foreman. The Select offers only roles the viewer
                may hand out (the server enforces the same ladder); below the
                top tier the section turns read-only for a peer or superior.
                Promoting somebody with no Telegram is allowed and always was
                the point — what they lack is a password, and the step below
                issues one. Telegram is then demanded at their first login,
                which is where refusing it actually keeps anybody out. */}
            {canGrantElite && (
                <div className="mt-6 rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
                    <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                        <UserCog size={16} aria-hidden="true" />
                        Права доступу
                    </span>
                    {canChangeRole ? (
                        <>
                            <p className="text-sm font-semibold text-ink">
                                {rightsMatchPost
                                    ? `Права: за посадою — ${roleLabelOf(worker.system_role)}`
                                    : `Права: ${roleLabelOf(worker.system_role)}`}
                            </p>
                            {!rightsMatchPost && postBundleCode && (
                                <p className="mt-1 text-xs text-ink-muted">
                                    {/* One template string, not three JSX children:
                                        a sentence split across text nodes is a
                                        sentence a screen reader reads in pieces. */}
                                    {`Посада «${getRoleLabel(editData.specialization)}» за замовчуванням дає «${roleLabelOf(postBundleCode)}».`}
                                </p>
                            )}
                            <div className="mt-2 flex flex-wrap gap-2">
                                {!rightsMatchPost &&
                                    postBundleCode &&
                                    canAssignRank(viewerRank, roleRankOf(postBundleCode)) && (
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            disabled={roleMutation.isPending}
                                            onClick={() => void handleRoleChange(postBundleCode)}
                                        >
                                            Застосувати права посади
                                        </Button>
                                    )}
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    onClick={() => setShowOtherRights((open) => !open)}
                                >
                                    {showOtherRights ? 'Згорнути' : 'Інші права…'}
                                </Button>
                            </div>
                            {showOtherRights && (
                                <>
                                    <Select
                                        selectSize="sm"
                                        className="mt-3 font-semibold"
                                        value={worker.system_role}
                                        disabled={roleMutation.isPending}
                                        options={roleOptions}
                                        onChange={(e) => void handleRoleChange(e.target.value)}
                                    />
                                    <p className="mt-2 text-xs text-ink-muted">
                                        {isSelf
                                            ? 'Це ваш профіль: собі можна призначити лише роль того самого рівня — знизити або підвищити її може лише інший керівник. Після зміни вашу сесію буде завершено.'
                                            : 'Права окремо від посади — для людини, яка виконує ще й іншу роботу. Посада вгорі лишається професією у звітах. Після зміни активну сесію людини буде завершено.'}
                                    </p>
                                </>
                            )}

                            {/* A forgotten temporary password has no recovery —
                                it is shown once and stored as bcrypt — so the
                                only repair is a new one. Not offered on your own
                                dossier: the server refuses it there, and the
                                place to change your own is your own cabinet. */}
                            {!isSelf && signsInWithPassword(worker.system_role) && (
                                <div className="mt-3 border-t border-line pt-3">
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        isLoading={passwordMutation.isPending}
                                        onClick={() => void handleIssuePassword()}
                                    >
                                        <KeyRound size={16} aria-hidden="true" />
                                        Видати тимчасовий пароль
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        Якщо людина забула пароль або ще не отримала його. Старий
                                        перестане діяти, активну сесію буде завершено.
                                    </p>
                                </div>
                            )}
                        </>
                    ) : (
                        <p className="text-sm text-ink-muted">
                            {roleLabelOf(worker.system_role)} — роль, рівну вашій або вищу, може
                            змінити лише вищий керівник.
                        </p>
                    )}
                </div>
            )}

            {/* PANEL ACCESS — an OVERRIDE, and only ever that.
                core/security.py adds ACCESS_CONTROL_PANEL from `is_elite` only
                when the person's role has not already granted it. So on a
                «Керівник» the switch showed «вимкнено» while its owner was
                standing inside the panel, and flipping it changed nothing at
                all: «что это за магия такая… кнопка просто не рабочая»
                (owner, 19.08.2026). Whether the role grants it is data the
                dossier already has — `permissions` on each bundle from
                «Системні ролі» — so it is read, not guessed from a role list. */}
            {canGrantElite &&
                ['sub_admin', 'shift_supervisor', 'hr', 'director', 'super_admin'].includes(
                    worker.system_role,
                ) &&
                (panelAccessFromRole ? (
                    <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4">
                        <span className="inline-flex items-center gap-2 text-sm font-semibold text-ink">
                            <ShieldCheck size={16} aria-hidden="true" />
                            Доступ до Панелі керування — за роллю «{roleLabelOf(worker.system_role)}
                            »
                        </span>
                        <p className="mt-1 text-xs text-ink-muted">
                            Окремий дозвіл не потрібен. Щоб забрати доступ, змініть роль вище або
                            приберіть право «Доступ до панелі» з цього набору у «Системних ролях».
                        </p>
                    </div>
                ) : (
                    <Switch
                        checked={Boolean(worker.is_elite)}
                        // In flight the switch cannot be trusted to show the
                        // truth yet, and a second tap would race the first.
                        disabled={eliteMutation.isPending}
                        onChange={(next) => eliteMutation.mutate(next)}
                        label="Доступ до Панелі керування"
                        description="Елітний бригадир бачить панель, але не журнал дій і не системні налаштування"
                        className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50"
                    />
                ))}
        </Modal>
    );
}
