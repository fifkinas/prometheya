import { useEffect, useRef, useState } from 'react';
import { Clock, KeyRound, RotateCcw, ShieldAlert, Unlink, UserCog } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { adminApi, type EntryWithoutQr, type WorkerRights } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Switch, useConfirm, useToast } from '@/components/ui';
import PermissionMatrix, {
    type PermissionMatrixRow,
} from '@/features/control-panel/sections/widgets/PermissionMatrix';
import { catalogFields } from '@/features/control-panel/sections/widgets/permissionHints';
import { sectionsFor } from '@/features/panel/sections';
import { BUNDLE_KIND_LABEL } from '@/lib/roles';
import { rightsExceptions } from '@/features/staff/rightsExceptions';

/**
 * Whose right it is to change somebody's rights («Л-2d», fix 6).
 *
 * Exported because the frames draw this sentence where the matrix would be:
 * the «Права» tab is built for every reader now, and a tab that quietly went
 * missing on one card and not another was the «rights read differently on
 * different screens» complaint said in tabs.
 */
export const RIGHTS_TAB_REFUSAL =
    'Права змінює той, хто має право «Призначає ролі». Попросіть директора або відділ кадрів.';

/**
 * What the panel right actually opens for THIS person («Л-2d», fix 5).
 *
 * `access_control_panel` opens the door and nothing behind it: every section in
 * the panel carries a right of its own, so somebody handed the panel alone
 * lands on an empty shell. The row says which sections this person's other
 * rights already open, and says so before the tick rather than after it.
 * `rank` is the person's step: «Розподіл» («И-6e») opens by it, and an older
 * server that sends none leaves that section off the list.
 */
function panelHint(
    effective: readonly string[],
    allowed: readonly string[] | null,
    rank: number | undefined,
): string {
    const sections = sectionsFor(effective, allowed, rank);
    if (sections.length === 0) {
        return (
            'Жодного розділу: панель відкриється порожньою. Кожен розділ відкриває окреме ' +
            'право — почніть із «Бачить явку і виробіток усіх».'
        );
    }
    return `Відкриє розділи: ${sections.join(', ')}.`;
}

/**
 * The worker-row switch «Права» draws in its first group («Ч-2»).
 *
 * It used to sit in «Дані» beside the stealth level, and the owner asked for
 * every switch of a person in one tab, sorted by what it opens. It is still
 * the card's own field: written into the dossier's edit buffer and saved by
 * the card's save — the same diff that sends a flag only when it changed, the
 * same route and the same gates — so nothing about who may change it moved.
 * «Поза рейтингом» stood beside it until «M2-31»: it hid a person from the
 * shop-floor TV board only, and went with the board.
 */
export interface DossierFlags {
    canMarkSelf: boolean;
    /** Whether «Може відмічати себе» means anything on this card (`marks_own_hours`). */
    offersSelfMark: boolean;
    /** Where the switch starts on this person's post («Ч-1»); absent on an older server. */
    selfMarkDefault?: boolean | undefined;
    onChange: (patch: { can_mark_self?: boolean }) => void;
    /** Whether the switch differs from the saved card. */
    dirty: boolean;
    onSave: () => void;
    isSaving: boolean;
}

/** The group the switch belongs to, as the server names it. */
const FLAGS_GROUP = 'attendance';

/** What each switch does, under its label — the card's own words. */
const FLAG_TEXT = {
    can_mark_self: {
        label: 'Може відмічати себе',
        description:
            'Показувати людину в її власному списку явки. Зазвичай не потрібно: відмітка ставиться ' +
            'сама, коли вона здає звіт',
    },
} as const;

type FlagCode = keyof typeof FLAG_TEXT;
const isFlag = (code: string): code is FlagCode => code in FLAG_TEXT;

/**
 * The switch as a matrix row, in the server's words where it sent them.
 *
 * «Може відмічати себе» is drawn only where `self_mark_is_offered` says it
 * means anything — a line worker never looks at an attendance list, and HR
 * never marks herself, by bundle or by post (16.10.2026).
 */
function flagRows(
    flags: DossierFlags,
    serverFlags: readonly { code: string; label: string; condition_uk: string }[],
): PermissionMatrixRow[] {
    const server = (code: FlagCode) => serverFlags.find((f) => f.code === code);
    const rows: PermissionMatrixRow[] = [];
    if (flags.offersSelfMark) {
        rows.push({
            code: 'can_mark_self',
            label: server('can_mark_self')?.label ?? FLAG_TEXT.can_mark_self.label,
            checked: flags.canMarkSelf,
            disabled: flags.isSaving,
            group: FLAGS_GROUP,
            description: (
                <>
                    {FLAG_TEXT.can_mark_self.description}
                    {/* «Ч-1»: where the switch starts on this post, so a hand-set
                        deviation is visible. Absent on an older backend. */}
                    {flags.selfMarkDefault !== undefined && (
                        <span className="block" data-testid="self-mark-default">
                            За посадою: {flags.selfMarkDefault ? 'увімкнено' : 'вимкнено'}
                        </span>
                    )}
                </>
            ),
            condition: server('can_mark_self')?.condition_uk ?? null,
        });
    }
    return rows;
}

/** The switch is saved with the card, so an unsaved flip says so. */
function FlagsSaveBar({ flags }: { flags: DossierFlags }) {
    if (!flags.dirty) return null;
    return (
        <div
            role="status"
            className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning px-3 py-2"
        >
            <p className="text-sm text-ink">
                «Може відмічати себе» зберігається разом із карткою — ще не збережено.
            </p>
            <Button
                type="button"
                size="sm"
                variant="primary"
                isLoading={flags.isSaving}
                onClick={flags.onSave}
            >
                Зберегти
            </Button>
        </div>
    );
}

const toggleFlag = (flags: DossierFlags, code: FlagCode, next: boolean) =>
    flags.onChange({ [code]: next });

/**
 * The switch alone, for a reader who keeps the card but may not change
 * rights (`manage_system` without `assign_roles`): the rights payload is not
 * theirs to read, and the switch was theirs before «Ч-2» moved it here.
 * Nothing at all where the switch means nothing on this card — a matrix with
 * no rows would be an empty frame under the refusal.
 */
export function DossierFlagsBlock({ flags }: { flags: DossierFlags }) {
    const rows = flagRows(flags, []);
    if (rows.length === 0) return null;
    return (
        <div className="mt-4">
            <FlagsSaveBar flags={flags} />
            <PermissionMatrix
                rows={rows}
                onToggle={(code, next) => {
                    if (isFlag(code)) toggleFlag(flags, code, next);
                }}
            />
        </div>
    );
}

interface DossierRightsProps {
    workerId: number;
    /** Whether this dossier is the viewer's own — the password tools hide. */
    isSelf: boolean;
    /**
     * Whether the base below is the POST's own bundle rather than a named one
     * («Л-2d», fix 3).
     *
     * The payload sends the bundle's label and nothing else, and since D1 a
     * post's bundle is labelled after the post — so «Старший» the post and
     * «Старший» the named bundle print the same word under the same sentence,
     * while granting different things. The frame knows the person's role code,
     * so it answers the question the label cannot.
     */
    wearsPostBundle?: boolean;
    /** Opens the form that asks for the person's current password first. */
    onChangePassword: () => void;
    /** Whether the viewer is rank 5 or up («Х-2») — the server checks too. */
    canResetPassword: boolean;
    onResetPassword: () => void;
    isResettingPassword: boolean;
    /** Whether the viewer holds `assign_roles` — a lower bar than the reset's. */
    canReopenFirstPassword: boolean;
    /**
     * Whether the viewer may open the tablet for a plant account — rank 5 and
     * up on top of `assign_roles` («Х-4c», 10.10.2026); the server checks too.
     */
    canOpenTablet: boolean;
    onReopenFirstPassword: () => void;
    isReopeningFirstPassword: boolean;
    /** The six digits the last «Відкрити вікно» gave, to read out («СК-32»). */
    firstPasswordCode?: string | null;
    /** `manage_system` and rank 5 and up, as on the server; drawn only with a chat bound. */
    canClearTelegram?: boolean;
    onClearTelegram?: () => void;
    isClearingTelegram?: boolean;
    /**
     * The card's two switches, drawn in the first group («Ч-2»). Null for a
     * reader the card does not offer them to — the same `manage_system` line
     * «Дані» drew them behind.
     */
    flags?: DossierFlags | null;
}

/** «до 14:35» — the same clock every other panel here prints. */
function untilLabel(iso: string) {
    return new Date(iso).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
}

/** Who may move «Вхід без QR-коду» — the server's rank refusal, said before the click. */
export const ENTRY_WITHOUT_QR_KEEPERS = 'Вмикає керівник зміни, директор або програміст';

/**
 * What the switch is for, under the server's sentence («СК-48b»). The owner
 * read it as a daily door (09.12.2026); it is the road to a missing password
 * and nothing else.
 */
export const ENTRY_WITHOUT_QR_WHEN =
    'Потрібно лише тоді, коли пароля немає: після призначення або скидання. ' +
    'Щоденний вхід — за паролем і Telegram, звідки завгодно.';

/** The plant window's nature, under its button («СК-48b»). */
export const FIRST_PASSWORD_WINDOW_ONE_TIME =
    'Вікно одноразове: година й один код. Після нового пароля воно зникає.';

/**
 * The road for a person outside the plant, under a missing password while the
 * switch is off («СК-48b»): to a reader who may move the switch, where it is;
 * to one who may not, whom to ask.
 */
export const OUTSIDE_PLANT_TURN_ON =
    "Людина не на заводі? Увімкніть «Вхід без QR-коду» вище — під ним з'явиться " +
    '«Відкрити вікно для пароля».';
export const OUTSIDE_PLANT_ASK =
    'Людина не на заводі? Попросіть керівника зміни або директора відкрити їй вікно для пароля.';

/**
 * «Відкрити вікно для пароля»: the hour and the six digits shown once.
 *
 * The partner's button since «СК-32», and since «СК-48» also the button of a
 * plant password post whose card holds «Вхід без QR-коду» — the server sends
 * both down the same branch, so both cards draw the same control and the same
 * sentences. `code` is what the last press returned; the caller decides when
 * it is still worth reading out.
 */
function FirstPasswordHour({
    isLoading,
    onOpen,
    code,
    windowRunning,
    openUntil,
    oneTime = false,
}: {
    isLoading: boolean;
    onOpen: () => void;
    code: string | null;
    windowRunning: boolean;
    openUntil: string | null;
    /** The plant account's window («СК-48b»): says it is spent by the password. */
    oneTime?: boolean;
}) {
    return (
        <div>
            <Button
                type="button"
                size="sm"
                variant="outline"
                isLoading={isLoading}
                onClick={onOpen}
            >
                <Clock size={16} aria-hidden="true" />
                Відкрити вікно для пароля
            </Button>
            {code && (
                <p role="status" className="mt-2 text-sm text-ink">
                    Код для людини:{' '}
                    <span className="font-semibold tabular-nums">
                        {code.slice(0, 3)} {code.slice(3)}
                    </span>
                    . Прочитайте його людині: він показаний один раз.
                </p>
            )}
            <p className="mt-2 text-xs text-ink-muted">
                {windowRunning && openUntil
                    ? `Вікно відкрите до ${untilLabel(openUntil)}. Людина ` +
                      'входить на сайті за своїм номером телефону, вводить ' +
                      'код від вас і придумує пароль. Без коду пароль не ' +
                      'збережеться: кнопка дає новий код і відлічує годину заново.'
                    : 'Людина ще не придумала свій пароль. Кнопка відкриває ' +
                      'годину й показує одноразовий код: прочитайте його людині, ' +
                      'і вона введе його на сайті разом зі своїм номером телефону.'}
            </p>
            {oneTime && (
                <p className="mt-1 text-xs text-ink-muted">{FIRST_PASSWORD_WINDOW_ONE_TIME}</p>
            )}
        </div>
    );
}

/**
 * The switch «Вхід без QR-коду» («СК-48»), drawn only where the server sent
 * it — a password post of the plant; on a floor post the field is null and
 * the tab draws nothing.
 *
 * A write of its own, not part of the card's save: the route journals and
 * announces each change, and it is undone by the same click, so no dialog.
 * The switch draws the server's state alone — while the PUT is on its way it
 * is held still, and a refusal leaves it where it was with the reason said.
 */
function EntryWithoutQrBlock({
    state,
    isSelf,
    isSaving,
    onChange,
}: {
    state: EntryWithoutQr;
    isSelf: boolean;
    isSaving: boolean;
    onChange: (enabled: boolean) => void;
}) {
    return (
        <div className="mt-4 border-t border-line pt-3" data-testid="entry-without-qr">
            <Switch
                checked={state.enabled}
                onChange={onChange}
                disabled={!state.can_set || isSaving}
                label="Вхід без QR-коду"
                description={
                    <>
                        {state.sentence}
                        <span className="mt-1 block">{ENTRY_WITHOUT_QR_WHEN}</span>
                    </>
                }
            />
            {!state.can_set && (
                <p className="mt-2 text-xs text-ink-muted">
                    {/* The server's own two refusals, said before the click. */}
                    {isSelf ? 'Собі цей перемикач не вмикають' : ENTRY_WITHOUT_QR_KEEPERS}
                </p>
            )}
        </div>
    );
}

/**
 * How long the matrix must be still before the burst's one toast is said.
 *
 * 11.09.2026, «вкладка права плохо работают»: five ticks in a row stacked five
 * toasts over the matrix being ticked. 600 ms is longer than the gap between
 * two deliberate clicks and shorter than the moment a person waits for an
 * answer after the last one.
 */
const QUIET_MS = 600;

/** `list` with `code` in it or out of it, whichever `on` says. */
function withCell(list: string[], code: string, on: boolean): string[] {
    if (on) return list.includes(code) ? list : [...list, code];
    return list.filter((c) => c !== code);
}

/**
 * The burst's one line, or null when it changed nothing.
 *
 * Module-level so the timer's flush and the unmount flush say it the same way
 * without the effect having to depend on a function rebuilt every render.
 */
function burstLine(updated: number, ended: number): string | null {
    if (updated === 0) return null;
    return ended > 0
        ? `Права оновлено: ${updated}. Активних сесій завершено: ${ended}`
        : `Права оновлено: ${updated}`;
}

/**
 * The middle of the sentence that names the move; null when the bundle stays.
 *
 * The second half of what «Повернути права посади» does, and for some people
 * the whole of it: since the «К-N8» review (11.09.2026) the button is offered
 * to a person whose deviation IS the bundle — a senior appointed before D1,
 * with not one marked checkbox on his matrix. A sentence about marks describes
 * nothing on his screen, so it names the move instead.
 */
function bundleMove(rights: WorkerRights): string | null {
    const base = rights.post_base;
    if (!base?.moves_bundle) return null;
    return `з набору «${rights.role_label}» на базу посади «${base.label}»`;
}

/** The standing sentence under the button: what a press would take away. */
function applyBaseHint(rights: WorkerRights): string {
    const move = bundleMove(rights);
    const cleared = 'Знімає всі позначки «змінено вручну» і «знято вручну»';
    if (!move) return `${cleared} — людина повертається до бази своєї посади.`;
    if (rightsExceptions(rights).length > 0) return `${cleared} і переводить людину ${move}.`;
    return `Переводить людину ${move}.`;
}

/**
 * The dossier's «Права» tab: the post's base plus personal checkboxes.
 *
 * Since D1 the post carries the base rights and the person carries the
 * deviations — «в досье огромнейший список прав, поиск, галочки» (owner,
 * 29.08.2026). Each click writes ONE cell through its own PUT, so two open
 * panels cannot silently undo each other and the journal names the right.
 *
 * Every rule arrives as data (`editable`, `refusal`, `locked`,
 * `viewer_permissions`), so a checkbox the server would refuse is grey with
 * the reason under it instead of answering 403 after the click.
 */
export default function DossierRights({
    workerId,
    isSelf,
    wearsPostBundle = false,
    onChangePassword,
    canResetPassword,
    onResetPassword,
    isResettingPassword,
    canReopenFirstPassword,
    canOpenTablet,
    onReopenFirstPassword,
    isReopeningFirstPassword,
    firstPasswordCode = null,
    canClearTelegram = false,
    onClearTelegram,
    isClearingTelegram = false,
    flags = null,
}: DossierRightsProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    // Fresh per open, like the contacts: rights are edited from two panels
    // and a stale matrix would offer to grant what is already granted.
    const { data: rights, error } = useQuery({
        queryKey: staffKeys.workerRights(workerId),
        queryFn: () => adminApi.getWorkerRights(workerId),
        staleTime: 0,
    });

    // The rights whose PUT is still on its way. Per row since 11.09.2026: the
    // whole matrix used to lock on any one click, which made ticking five
    // rights five waits. Only the row in flight is held now — enough to stop a
    // double click from sending two opposite PUTs for one right.
    //
    // A map to the asked-for state rather than a set since «Ч-3»: the row
    // draws the state it is going to, so the hint about what else it needs
    // appears the moment the switch is flipped, not when the answer lands.
    const [pending, setPending] = useState<ReadonlyMap<string, boolean>>(() => new Map());

    // The burst's tally, written only from the mutation's callbacks and the
    // timer — never during a render.
    const updatedRef = useRef(0);
    const sessionsEndedRef = useRef(0);
    const inFlightRef = useRef(0);
    const quietTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    /**
     * Say the burst in one toast and start counting again.
     *
     * «Права оновлено: {n}» is the owner's line. The sessions sentence rides
     * behind it only when a revoke really ended somebody's sessions: that is
     * the one side effect the person at the screen cannot see, and it was said
     * on every revoke before the toasts were merged.
     */
    const flushToast = () => {
        const line = burstLine(updatedRef.current, sessionsEndedRef.current);
        updatedRef.current = 0;
        sessionsEndedRef.current = 0;
        if (line) toast.success(line);
    };

    const restartQuietTimer = () => {
        if (quietTimerRef.current) clearTimeout(quietTimerRef.current);
        quietTimerRef.current = setTimeout(() => {
            quietTimerRef.current = null;
            // A tick still on its way restarts the clock when it lands, so the
            // burst is never reported one PUT short.
            if (inFlightRef.current === 0) flushToast();
        }, QUIET_MS);
    };

    // Closing the dossier inside the quiet period still says what was done:
    // the toasts live above this component, so the line outlives it.
    //
    // The flush is spelled out rather than calling `flushToast`: naming that
    // render-scoped function would put it in the deps and fire this cleanup
    // on every render, and silencing the deps rule instead made the React
    // Compiler skip the whole component (review, 11.09.2026). `toast` is
    // memoised by ToastProvider, so the cleanup still runs only on unmount.
    useEffect(
        () => () => {
            if (quietTimerRef.current) clearTimeout(quietTimerRef.current);
            quietTimerRef.current = null;
            const line = burstLine(updatedRef.current, sessionsEndedRef.current);
            updatedRef.current = 0;
            sessionsEndedRef.current = 0;
            if (line) toast.success(line);
        },
        [toast],
    );

    const toggleMut = useMutation({
        mutationFn: ({ code, enabled }: { code: string; enabled: boolean }) =>
            adminApi.setWorkerPermission(workerId, code, enabled),
        onMutate: ({ code, enabled }) => {
            inFlightRef.current += 1;
            setPending((prev) => new Map(prev).set(code, enabled));
        },
        onSuccess: (res, { code }) => {
            const { changed, sessions_ended, granted, revoked, effective } = res.data;
            const notActing = res.data.not_acting ?? [];
            if (changed && granted && revoked && effective) {
                // «БХ-2c»: a hard pair lets one click move ANOTHER row (the
                // payroll switched off holds the pay rules back), which the
                // cell below cannot carry, so a change elsewhere in
                // `not_acting` reads the tab again.
                const before =
                    queryClient.getQueryData<WorkerRights>(staffKeys.workerRights(workerId))
                        ?.not_acting ?? [];
                const elsewhere = (list: readonly string[]) =>
                    list
                        .filter((c) => c !== code)
                        .sort((a, b) => a.localeCompare(b))
                        .join(',');
                const othersMoved = elsewhere(before) !== elsewhere(notActing);
                // Only this right's cell is taken from the answer. With rows
                // in flight side by side, the answers can land out of order,
                // and writing each one's whole arrays would let an older answer
                // un-tick a neighbour a newer one had just ticked.
                queryClient.setQueryData<WorkerRights>(
                    staffKeys.workerRights(workerId),
                    (current) =>
                        current
                            ? {
                                  ...current,
                                  granted: withCell(current.granted, code, granted.includes(code)),
                                  revoked: withCell(current.revoked, code, revoked.includes(code)),
                                  effective: withCell(
                                      current.effective,
                                      code,
                                      effective.includes(code),
                                  ),
                                  not_acting: withCell(
                                      current.not_acting ?? [],
                                      code,
                                      notActing.includes(code),
                                  ),
                              }
                            : current,
                );
                if (othersMoved) {
                    void queryClient.invalidateQueries({
                        queryKey: staffKeys.workerRights(workerId),
                    });
                }
            }
            updatedRef.current += 1;
            sessionsEndedRef.current += sessions_ended;
        },
        // At once and in the server's own sentence: a refusal is not part of
        // any burst, and the person has to know before the next tick.
        onError: (err: Error) => toast.error(err.message, 6000),
        onSettled: (_res, _err, { code }) => {
            inFlightRef.current -= 1;
            setPending((prev) => {
                const next = new Map(prev);
                next.delete(code);
                return next;
            });
            restartQuietTimer();
        },
    });

    // «Повернути права посади» («К-N6»): the wipe a post change makes by
    // default, without the post change — for the exceptions somebody chose to
    // keep across a move and no longer wants. One request for the whole
    // overlay, not one PUT per checkbox: the journal should say what was done.
    const applyBaseMut = useMutation({
        mutationFn: () => adminApi.applyPostBaseRights(workerId),
        onSuccess: (res) => {
            const { removed_overrides, sessions_ended } = res.data;
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerRights(workerId) });
            toast.success(
                'Застосовано права посади' +
                    (removed_overrides > 0 ? `, знято винятків: ${removed_overrides}` : '') +
                    (sessions_ended > 0 ? `. Активних сесій завершено: ${sessions_ended}` : ''),
            );
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    // «Вхід без QR-коду» («СК-48»). The answer is the card's new state, written
    // into the tab at once; the rights are read again too, because switching
    // shuts a running hour on the server and the button's sentence reads it.
    const entryMut = useMutation({
        mutationFn: (enabled: boolean) => adminApi.setEntryWithoutQr(workerId, enabled),
        onSuccess: (res, enabled) => {
            queryClient.setQueryData<WorkerRights>(staffKeys.workerRights(workerId), (current) =>
                current ? { ...current, entry_without_qr: res.data } : current,
            );
            void queryClient.invalidateQueries({ queryKey: staffKeys.workerRights(workerId) });
            const name = rights?.full_name;
            const what = enabled ? 'Вхід без QR-коду увімкнено' : 'Вхід без QR-коду вимкнено';
            toast.success(name ? `${what}: ${name}` : what);
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    // Asked, because what goes is not written down anywhere else: once the
    // two arrays are empty, nobody can tell which rights were the person's own.
    const askThenApplyBase = async (current: WorkerRights) => {
        const gone = rightsExceptions(current);
        const move = bundleMove(current);
        const base = current.post_base;
        const parts: string[] = [];
        // «Л-0» (12.09.2026): a post without a dictionary row has «Працівник»
        // for its base by fallback — the foreman's case — and a dialog that did
        // not say so read as «Бригадир» → «Бригадир» while meaning eight rights
        // and the password gone. Said first: it is the reason for what follows.
        if (base?.post_in_dictionary === false && base.post_label) {
            parts.push(
                `Посада «${base.post_label}» не має рядка в «Довіднику посад», тому правами ` +
                    `посади є набір «${base.label}». Спочатку оберіть посаду з довідника, ` +
                    'якщо це не те, що ви хочете.',
            );
        }
        if (gone.length > 0) {
            parts.push(
                `Персональні винятки, які зникнуть (${gone.length}): ` +
                    `${gone.map((e) => e.label).join(', ')}.`,
            );
        }
        // The bundle's own losses, named one by one — minus the hand-granted
        // rights the sentence above has already listed. The server answers
        // with everything held today that the base lacks; the split into two
        // sentences is this screen's, so no right is read twice.
        const named = new Set(gone.map((e) => e.code));
        const losing = (base?.losing ?? []).filter((l) => !named.has(l.code));
        if (base && move && losing.length > 0) {
            parts.push(
                `Людина перейде на набір «${base.label}» і втратить: ` +
                    `${losing.map((l) => l.label_uk).join(', ')}.`,
            );
        } else if (move) {
            parts.push(`Людина перейде ${move}.`);
        }
        if (parts.length === 0) parts.push('Людина повернеться до бази посади.');
        if (base?.loses_password_login) {
            parts.push('Вхід за паролем припиниться — далі лише QR.');
        }
        // The server's answer and not a count made here: a bundle move ends the
        // sessions even with both arrays empty — the «К-N8» case, where this
        // used to be the one path that warned about nothing and logged the
        // person off anyway — while giving back a hand-revoked right ends none.
        // The fallback is the old rule, for a rolled-back server.
        const endsSessions = base?.ends_sessions ?? current.granted.length > 0;
        if (endsSessions) {
            parts.push('Активні сесії людини буде завершено — увійти доведеться заново.');
        }
        const ok = await confirm({
            title: 'Повернути права посади?',
            message: parts.join(' '),
            confirmLabel: 'Повернути права посади',
        });
        if (ok) applyBaseMut.mutate();
    };

    // Whether the hour to invent a first password is still running — the
    // server's answer, not a comparison made here. A tab left open since the
    // morning holds a stale clock, and the sentence under the button is the
    // only place a director learns which of the two things they are doing.
    const openUntil = rights?.first_password_open_until ?? null;
    const windowRunning = rights?.first_password_open === true;

    return (
        <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4">
            <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                <UserCog size={16} aria-hidden="true" />
                Права доступу
            </span>

            {error ? (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {error.message}
                </p>
            ) : !rights ? (
                <p className="text-sm text-ink-subtle">Завантаження…</p>
            ) : (
                <>
                    {/* The badge, not the sentence, says where the base comes
                        from: «База — за посадою» was a half-truth for the
                        people who wear a named bundle over their post, and
                        those are exactly the people whose rights get argued
                        about. */}
                    <p className="flex flex-wrap items-center gap-2 text-sm text-ink">
                        <span>База:</span>
                        <b>{rights.role_label}</b>
                        <Badge tone="neutral" size="sm">
                            {wearsPostBundle ? BUNDLE_KIND_LABEL.post : BUNDLE_KIND_LABEL.bundle}
                        </Badge>
                    </p>
                    <p className="mb-3 mt-1 text-xs text-ink-muted">
                        {wearsPostBundle
                            ? 'Права цієї посади однакові в усіх, хто її обіймає; змінюють їх у «Довіднику посад».'
                            : 'Цей набір прав людина носить понад свою посаду; змінюють його у «Системних ролях».'}{' '}
                        Галочки нижче — особисті винятки понад базу чи всупереч їй. Під час зміни
                        посади їх можна зняти разом зі старою посадою або залишити.
                    </p>

                    {!rights.editable && rights.refusal && (
                        <p className="mb-3 rounded-md bg-surface-raised px-3 py-2 text-sm text-ink-muted">
                            {rights.refusal}
                        </p>
                    )}

                    {flags && <FlagsSaveBar flags={flags} />}

                    <PermissionMatrix
                        groups={rights.permission_groups}
                        rows={[
                            ...(flags
                                ? flagRows(
                                      flags,
                                      rights.permission_groups?.find((g) => g.code === FLAGS_GROUP)
                                          ?.flags ?? [],
                                  )
                                : []),
                            ...rights.all_permissions.map((permission): PermissionMatrixRow => {
                                const { code, label } = permission;
                                // «БХ-2c»: on when it acts, or when the stored
                                // state switches it on and a hard pair holds it
                                // back; the matrix's own hint then says
                                // «Увімкнено, але не діє» and names the pair.
                                const saved =
                                    rights.effective.includes(code) ||
                                    (rights.not_acting ?? []).includes(code);
                                const checked = pending.get(code) ?? saved;
                                const isLocked = rights.locked.includes(code);
                                const held = rights.viewer_permissions.includes(code);
                                // Granting needs the right in the viewer's own
                                // hands; taking away does not — the server draws
                                // the same line in set_worker_permission.
                                const unreachable = !saved && !held;
                                // «Ч-2»: the grants this card refuses whoever
                                // asks — a rank-5 key below rank 5, a
                                // programmer's key on anybody else — in the
                                // server's own sentence.
                                const blocked = saved ? undefined : rights.blocked?.[code];
                                return {
                                    code,
                                    label,
                                    checked,
                                    ...catalogFields(permission),
                                    disabled:
                                        !rights.editable ||
                                        isLocked ||
                                        unreachable ||
                                        blocked !== undefined ||
                                        pending.has(code),
                                    ...(isLocked
                                        ? {
                                              description:
                                                  '«Директор» — аварійний доступ, це право незнімне',
                                          }
                                        : blocked
                                          ? { description: blocked }
                                          : unreachable
                                            ? { description: 'Цього права немає у вас' }
                                            : // The one right that opens a door and
                                              // nothing behind it — so the row says
                                              // what is behind it for this person.
                                              code === 'access_control_panel'
                                              ? {
                                                    description: panelHint(
                                                        rights.effective,
                                                        rights.panel_sections ?? null,
                                                        rights.rank,
                                                    ),
                                                }
                                              : {}),
                                    // A deviation, and only a deviation: a right
                                    // the base already carries is not
                                    // «змінено вручну» just because somebody also ticked it
                                    // by hand, and marking it that way sent readers
                                    // looking for a decision nobody made.
                                    ...(rights.granted.includes(code) && !rights.base.includes(code)
                                        ? { badge: 'змінено вручну' }
                                        : rights.revoked.includes(code)
                                          ? { badge: 'знято вручну' }
                                          : {}),
                                };
                            }),
                        ]}
                        onToggle={(code, enabled) => {
                            if (isFlag(code)) {
                                if (flags) toggleFlag(flags, code, enabled);
                                return;
                            }
                            toggleMut.mutate({ code, enabled });
                        }}
                    />

                    {/* Only when there is something to give back, and only to
                        a viewer the server lets edit this person — the same
                        `editable` the checkboxes above obey. The fallback
                        count is for a rolled-back server without the flag. */}
                    {rights.editable &&
                        (rights.has_custom_rights ??
                            rights.granted.length + rights.revoked.length > 0) && (
                            <div className="mt-4 border-t border-line pt-3">
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    isLoading={applyBaseMut.isPending}
                                    onClick={() => void askThenApplyBase(rights)}
                                >
                                    <RotateCcw size={16} aria-hidden="true" />
                                    Повернути права посади
                                </Button>
                                <p className="mt-2 text-xs text-ink-muted">
                                    {applyBaseHint(rights)}
                                </p>
                            </div>
                        )}

                    {rights.entry_without_qr && (
                        <EntryWithoutQrBlock
                            state={rights.entry_without_qr}
                            isSelf={isSelf}
                            isSaving={entryMut.isPending}
                            onChange={(enabled) => entryMut.mutate(enabled)}
                        />
                    )}

                    {/* Two doors, and which one is right depends on whether the
                        person still knows their password. Neither is offered on
                        your own dossier: the server refuses both there, and your
                        own password is changed in your own cabinet. */}
                    {!isSelf && rights.long_session && (
                        <div className="mt-4 flex flex-col gap-3 border-t border-line pt-3">
                            {/* Only for an account that has no password yet,
                                which is the only state this route accepts —
                                offering it beside a working credential would be
                                a button whose single answer is 409. The field
                                is optional, so a rolled-back server hides it
                                rather than drawing a control its API lacks. */}
                            {/* «Х-4b» (09.10.2026): the hour is a partner's door
                                alone, and a plant account with no password gets in
                                at the tablet by one of two keys. A bound chat opens
                                it by itself, and the password typed there clears
                                that chat («СК-32»); without a chat a keeper opens it for
                                fifteen minutes with the person in front of them —
                                rank 5 and up since «Х-4c» (10.10.2026). */}
                            {/* «СК-48»: with «Вхід без QR-коду» on, the same
                                route gives this plant account the partner's hour
                                and code instead of the tablet's fifteen minutes,
                                whether a chat is bound or not — so the card
                                offers the partner's button. The code is read out
                                only while the hour runs: a switch turned off and
                                on again has killed the one on screen. */}
                            {rights.has_password === false &&
                                rights.is_external !== true &&
                                rights.entry_without_qr?.enabled === true &&
                                (canOpenTablet ? (
                                    <FirstPasswordHour
                                        isLoading={isReopeningFirstPassword}
                                        onOpen={onReopenFirstPassword}
                                        code={windowRunning ? firstPasswordCode : null}
                                        windowRunning={windowRunning}
                                        openUntil={openUntil}
                                        oneTime
                                    />
                                ) : (
                                    <p className="text-xs text-ink-muted">
                                        Пароль людина задає без заводу: вікно для пароля й код до
                                        нього їй дає керівник зміни або директор.
                                    </p>
                                ))}
                            {rights.has_password === false &&
                                rights.is_external !== true &&
                                rights.entry_without_qr?.enabled !== true &&
                                (rights.has_telegram === true ? (
                                    <p className="text-xs text-ink-muted">
                                        Планшет для нього відчинений: Telegram прив'язано. Після
                                        пароля людина підключить бота заново.
                                    </p>
                                ) : canOpenTablet ? (
                                    <div>
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            isLoading={isReopeningFirstPassword}
                                            onClick={onReopenFirstPassword}
                                        >
                                            <Clock size={16} aria-hidden="true" />
                                            Відчинити вхід без пароля на 15 хвилин
                                        </Button>
                                        <p className="mt-2 text-xs text-ink-muted">
                                            {windowRunning && openUntil
                                                ? `Вхід відчинено до ${untilLabel(openUntil)}: ` +
                                                  'людина сканує QR-код з екрана будь-якого столу, ' +
                                                  'вводить свій номер - і придумує пароль на телефоні.'
                                                : 'Людина сканує QR-код з екрана будь-якого столу, ' +
                                                  'вводить свій номер - і придумує пароль на телефоні.'}
                                        </p>
                                    </div>
                                ) : (
                                    <p className="text-xs text-ink-muted">
                                        Пароль людина придумує на телефоні, де вже увійшла; немає
                                        того телефону — вхід без пароля їй відчиняє керівник зміни
                                        або директор.
                                    </p>
                                ))}
                            {/* «СК-48b» (owner, 09.12.2026): the lines above are
                                the hall's roads; somebody in another building
                                needs the switch, and the card names it — or, to
                                a reader the switch refuses, who moves it. Only
                                where the server sent the switch at all. */}
                            {rights.has_password === false &&
                                rights.is_external !== true &&
                                rights.entry_without_qr != null &&
                                !rights.entry_without_qr.enabled && (
                                    <p
                                        className="text-xs text-ink-muted"
                                        data-testid="outside-plant-hint"
                                    >
                                        {rights.entry_without_qr.can_set
                                            ? OUTSIDE_PLANT_TURN_ON
                                            : OUTSIDE_PLANT_ASK}
                                    </p>
                                )}
                            {canReopenFirstPassword &&
                                rights.has_password === false &&
                                rights.is_external === true && (
                                    <FirstPasswordHour
                                        isLoading={isReopeningFirstPassword}
                                        onOpen={onReopenFirstPassword}
                                        code={firstPasswordCode}
                                        windowRunning={windowRunning}
                                        openUntil={openUntil}
                                    />
                                )}
                            <div>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={onChangePassword}
                                >
                                    <KeyRound size={16} aria-hidden="true" />
                                    Змінити пароль
                                </Button>
                                <p className="mt-2 text-xs text-ink-muted">
                                    Людина вводить свій поточний пароль, а потім новий. Активна
                                    сесія зберігається — виходити з акаунта не доведеться.
                                </p>
                            </div>
                            {canResetPassword && (
                                <div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="danger"
                                        isLoading={isResettingPassword}
                                        onClick={onResetPassword}
                                    >
                                        <ShieldAlert size={16} aria-hidden="true" />
                                        Скинути пароль
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        Якщо пароль забуто або скомпрометовано. Пароль зникає
                                        негайно, усі сесії людини завершуються, а новий вона
                                        придумає сама під час наступного входу.
                                    </p>
                                </div>
                            )}
                        </div>
                    )}

                    {/* Outside the block above: a plain worker has a chat too,
                        and no password tools to stand next to. Drawn for an old
                        chat that still has its say as well («СК-53»): a bind
                        from a new phone waits on it, and a lost phone says nothing. */}
                    {!isSelf &&
                        canClearTelegram &&
                        (rights.has_telegram === true || rights.old_telegram_has_say === true) && (
                            <div className="mt-4 border-t border-line pt-3">
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="danger"
                                    isLoading={isClearingTelegram}
                                    onClick={onClearTelegram}
                                >
                                    <Unlink size={16} aria-hidden="true" />
                                    Відключити Telegram
                                </Button>
                                <p className="mt-2 text-xs text-ink-muted">
                                    Якщо телефон загублено. Людина підключить новий Telegram сама:
                                    керівництво кнопкою на сайті після входу з паролем, працівник у
                                    «Мій профіль».
                                </p>
                            </div>
                        )}
                </>
            )}
        </div>
    );
}
