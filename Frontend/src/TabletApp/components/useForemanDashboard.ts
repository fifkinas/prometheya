import { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import type { CurrentShift, ServerAttendance, SyncShiftPayload, WorkerInfo } from '@/types';
import { foremanKeys } from '@/api/queryKeys';
import { todayLocalISO } from '@/lib/date';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import {
    useWorkersQuery,
    useCurrentShiftQuery,
    useShiftDayQuery,
} from '@/features/foreman/api/foremanQueries';
import type { ShiftDayRow } from '@/api/foreman.api';
import type { BatchChoice, BatchOutcome } from '@/TabletApp/components/tabs/AttendanceBatch';
import {
    useClearAttendanceMutation,
    useMarkEverybodyPresentMutation,
    useUpdateAttendanceMutation,
    useSyncShiftMutation,
    useArchiveWorkerMutation,
    useReopenShiftMutation,
} from '@/features/foreman/api/foremanMutations';
import { useConfirm } from '@/components/ui';
import type { ArchiveChoice } from '@/lib/workerStatus';
import { UNORDERED_SPEC, compareWorkers, normalizeRoleKey } from '@/lib/roles';
import { useForemanStore } from '@/store/useForemanStore';
import { enqueue } from '@/features/foreman/offlineShiftQueue';
import { stationErrorText } from '@/features/stations/stationErrors';
import type { AttendanceRecord } from '@/TabletApp/components/tabs/AttendanceTab';

/**
 * Does the post filter let this worker through?
 *
 * `activeFilters` BLOCKS posts, it does not admit them, and the key is the
 * canonical post key rather than the raw DB string — see useForemanStore for
 * why both halves matter. Exported so the rule is testable without standing up
 * the whole dashboard: it is the rule that hid 38 of 50 people.
 */
export const isPostVisible = (
    activeFilters: Record<string, boolean>,
    specialization?: string | null,
): boolean => activeFilters[normalizeRoleKey(specialization)] !== false;

/**
 * How long a just-marked row stays on the tab it was marked from.
 *
 * The owner kept both tabs («Вкладки оставить», 22.08.2026) and the tabs mean
 * a marked row belongs on the other one — so the instant a switch was flipped
 * the row vanished from under the finger that flipped it. 1.2 s is long enough
 * to see WHICH row answered and short enough that nobody waits for it.
 */
export const LINGER_MS = 1200;

/**
 * What a supervisor's book says after its own press («ДФ-3» C2, P-154): how
 * many marks went into the report and how many untouched default rows did
 * not. Both numbers are the server's answer, never counted here.
 */
export const handInSentence = (handedIn: number, leftOut: number): string =>
    `Зміну здано: відміток - ${handedIn}. Типових рядків, які не пішли у звіт, - ${leftOut}.`;

/**
 * How long a supervisor's book waits after the last settled mark before it
 * asks the server again for `undecided_count` («ДФ-3» C2). A run of taps is
 * one refetch, not one per tap.
 */
export const UNDECIDED_REFRESH_MS = 600;

/** What the last press or read came to; the save bar draws it («АУ-1»). */
interface BookStatus {
    text: string;
    type: 'success' | 'error' | 'warning' | '';
    /** Said about one mark: the next tap is about another, and ends it. */
    ofMark?: boolean;
}

const NOTHING_SAID: BookStatus = { text: '', type: '' };

const ALREADY_HANDED_IN: BookStatus = {
    text: 'Зміну вже здано - спершу відкличте звіт',
    type: 'warning',
    ofMark: true,
};

/** True only while the report waits on the device: see `reportWaiting`. */
const QUEUED_REPORT = 'Немає мережі: звіт збережено на цьому пристрої';

/** No answer, and the device refused to keep the report: this page is its only copy. */
const KEPT_NOWHERE =
    'Звіт не збережено: немає мережі, і цей пристрій не зміг його записати. ' +
    "Не закривайте сторінку і здайте звіт ще раз, коли зв'язок повернеться.";

/** Why there is no book on the screen: the server's own reason when it gave one. */
const notLoadedText = (error: unknown): string =>
    error instanceof ApiError && error.status < 500
        ? `Зміну не завантажено. ${stationErrorText(error)}`
        : 'Зміну не завантажено: сервер не відповів. Оновіть сторінку.';

export function useForemanDashboard({
    foremanCode,
    enabled = true,
    reportWaiting = true,
}: {
    foremanCode: string;
    /**
     * Whether this session may read a shift at all — `submit_reports`. Both
     * routes below are behind that right, and the panel is open to a visitor
     * who holds only `print_labels`. Defaults to true so every existing
     * caller and its tests keep asking.
     */
    enabled?: boolean;
    /**
     * Whether a report of this foreman's still waits on the device
     * (`useOfflineShiftReplay`). Once it was sent or refused, `QUEUED_REPORT`
     * is no longer true and is not said.
     */
    reportWaiting?: boolean;
}) {
    const queryClient = useQueryClient();

    // STRICT READS FROM THE CACHE
    const { data: workersList = [] } = useWorkersQuery(foremanCode, enabled);
    const {
        data: shiftData,
        isError: isShiftError,
        error: shiftError,
    } = useCurrentShiftQuery(foremanCode, enabled);
    // «Р-27» pass 2: the day under each name — output, forecast, table, mark.
    const { data: shiftDay } = useShiftDayQuery(enabled);
    const dayByWorker = useMemo(
        () => new Map<number, ShiftDayRow>((shiftDay?.workers ?? []).map((r) => [r.worker_id, r])),
        [shiftDay],
    );

    const updateAttMut = useUpdateAttendanceMutation();
    const clearAttMut = useClearAttendanceMutation();
    const allPresentMut = useMarkEverybodyPresentMutation();
    const syncShiftMut = useSyncShiftMutation();
    const archiveWorkerMut = useArchiveWorkerMutation();
    const reopenShiftMut = useReopenShiftMutation();
    const confirm = useConfirm();

    const [statusMsg, setStatusMsg] = useState<BookStatus>(NOTHING_SAID);

    const {
        searchQuery,
        showPresent,
        showAbsent,
        activeFilters,
        setModalConfig,
        setInfoModalWorker,
        setDeleteConfirmWorkerId,
    } = useForemanStore();

    const safeWorkers = useMemo(
        () => (Array.isArray(workersList) ? workersList : []),
        [workersList],
    );

    /**
     * The person holding the tablet, when the roster contains them at all.
     *
     * It contains them only if «Може відмічати себе» is on, which since
     * f1b6d3e9c257 is the default for every management rank. Their own day is
     * not a row in the crew list: it is answered above it, in «Моя явка», where
     * it cannot be scrolled past or lost inside a post filter.
     */
    const me = useMemo(
        () => safeWorkers.find((w: WorkerInfo) => w?.unique_code === foremanCode) ?? null,
        [safeWorkers, foremanCode],
    );

    /**
     * Everyone this roster is ABOUT: the list minus whoever is looking at it.
     *
     * Used by the counters and the post chips as well as the list itself,
     * because «Показано 12 з 13» counting the reader as one of the twelve is
     * the same mistake said with a number.
     */
    const crew = useMemo(
        () => safeWorkers.filter((w: WorkerInfo) => w?.unique_code !== foremanCode),
        [safeWorkers, foremanCode],
    );
    const showStatus = useCallback(
        (text: string, type: 'success' | 'error' | 'warning' | '') => setStatusMsg({ text, type }),
        [],
    );

    const shiftStatus = shiftData?.shift_status || 'draft';
    const currentShiftId = shiftData?.shift_id || null;
    const submittedAt = shiftData?.submitted_at ?? null;
    // «ДФ-3» C2: a supervisor's book — only the people he marked go in, and
    // the bar above the button says how many he has not touched.
    const decidedOnly = shiftData?.decided_only === true;
    const undecidedCount = shiftData?.undecided_count ?? 0;
    // What the server said this book's own press put in and left out. State,
    // not a toast: the bar keeps saying it while the shift stays handed in.
    // Only the press sets it — a replay drained later says nothing new.
    const [handIn, setHandIn] = useState<{
        shiftId: number | null;
        handedIn: number;
        leftOut: number;
    } | null>(null);
    // A book that went back to a draft was recalled: the last press's numbers
    // are gone. Cleared during render on the move into «draft» (React's «adjust
    // state on a prop change») — not on every draft render, because right
    // after a press the cached book still says draft until its refetch lands.
    // The press itself clears it first, so a later press — offline above all —
    // never shows an older press's numbers.
    const [seenStatus, setSeenStatus] = useState(shiftStatus);
    if (seenStatus !== shiftStatus) {
        setSeenStatus(shiftStatus);
        if (shiftStatus === 'draft') {
            setHandIn(null);
            // So is a refusal that was about the shift being handed in.
            setStatusMsg((said) => (said.type === 'error' || said.ofMark ? NOTHING_SAID : said));
        }
    }
    // Another day's book: a refusal or a warning was about the one before it.
    // A page left open overnight said «повторне закриття неможливе» over a
    // shift nobody had closed. A success goes by itself in four seconds.
    const [seenShiftId, setSeenShiftId] = useState(currentShiftId);
    if (seenShiftId !== currentShiftId) {
        setSeenShiftId(currentShiftId);
        if (seenShiftId !== null) {
            setStatusMsg((said) =>
                said.type === 'error' || said.type === 'warning' ? NOTHING_SAID : said,
            );
        }
    }
    const handInSummary =
        handIn?.shiftId === currentShiftId && shiftStatus !== 'draft'
            ? handInSentence(handIn.handedIn, handIn.leftOut)
            : null;

    // Read attendance STRAIGHT from the React Query cache
    const attendance = useMemo(() => {
        const cloudAtt: Record<number, AttendanceRecord> = {};
        if (shiftData?.attendances) {
            shiftData.attendances.forEach((a: ServerAttendance) => {
                cloudAtt[a.worker_id] = {
                    isPresent: a.is_present,
                    hours: a.hours,
                    minutes: a.minutes || 0,
                    absence_reason: a.absence_reason || null,
                    comment: a.comment || null,
                    lockedAt: a.locked_at || null,
                };
            });
        }
        return cloudAtt;
    }, [shiftData]);

    // Notes other foremen left today, straight from the same cache read.
    const othersComments = useMemo(() => shiftData?.others_comments ?? [], [shiftData]);
    // What they handed in about the same people («Р-23»), for the row's
    // «відмітив(ла) інакше» line.
    const othersMarks = useMemo(() => shiftData?.others_marks ?? [], [shiftData]);

    useEffect(() => {
        if (statusMsg.text && statusMsg.type === 'success') {
            const timer = setTimeout(() => setStatusMsg(NOTHING_SAID), 4000);
            return () => clearTimeout(timer);
        }
    }, [statusMsg]);

    // A derived value rather than an effect: a shift that failed to load is simply
    // another state of the same status line. The effect that wrote it into state
    // caused an extra cascading render and bought nothing. Only a book that is
    // not there: `isError` is true as well after a refresh failed over a book
    // that did load, and that one is still on the screen to work in.
    const notLoaded = isShiftError && !shiftData;
    const visibleStatus = useMemo<BookStatus>(() => {
        const said = statusMsg.text === QUEUED_REPORT && !reportWaiting ? NOTHING_SAID : statusMsg;
        return notLoaded && !said.text ? { text: notLoadedText(shiftError), type: 'error' } : said;
    }, [notLoaded, reportWaiting, shiftError, statusMsg]);

    /**
     * A handed-in book as it stood before an edit that still needs the recall;
     * null when there is none. A declined or failed recall puts it back, because
     * offline the refetch waits, and until it ran the screen showed hours that
     * no report holds («АУ-1»).
     */
    const handedInBook = useRef<CurrentShift | null>(null);

    // OPTIMISTIC UPDATE (the UI changes before the server answers)
    const updateCacheOptimistically = useCallback(
        (workerId: number, updater: (prev: AttendanceRecord) => AttendanceRecord) => {
            queryClient.setQueryData<CurrentShift>(foremanKeys.currentShift(), (oldData) => {
                if (!oldData) return oldData;
                if (oldData.shift_status === 'draft') handedInBook.current = null;
                else handedInBook.current ??= oldData;
                const attendances = oldData.attendances || [];

                const exists = attendances.some((a) => a.worker_id === workerId);
                const newAttendances = exists
                    ? [...attendances]
                    : [
                          ...attendances,
                          {
                              worker_id: workerId,
                              is_present: true,
                              hours: 9,
                              minutes: 0,
                              absence_reason: null,
                              comment: null,
                          },
                      ];

                return {
                    ...oldData,
                    attendances: newAttendances.map((a) => {
                        if (a.worker_id === workerId) {
                            const currentMapped: AttendanceRecord = {
                                isPresent: a.is_present,
                                hours: a.hours,
                                minutes: a.minutes || 0,
                                absence_reason: a.absence_reason || null,
                                comment: a.comment || null,
                                lockedAt: a.locked_at || null,
                            };
                            const updatedMapped = updater(currentMapped);
                            return {
                                ...a,
                                is_present: updatedMapped.isPresent,
                                hours: updatedMapped.hours,
                                minutes: updatedMapped.minutes,
                                absence_reason: updatedMapped.absence_reason,
                                comment: updatedMapped.comment,
                            };
                        }
                        return a;
                    }),
                };
            });
        },
        [queryClient],
    );

    /**
     * A mark the director has locked is not this panel's to change.
     *
     * The database refuses the write anyway — the foreman writers carry
     * `WHERE attendances.locked_at IS NULL` on their ON CONFLICT clause — but a
     * refusal the panel had already drawn optimistically reads as a broken
     * tablet: the number moves, then jumps back a few seconds later with no
     * explanation. Better to say why, and not move it at all.
     */
    const refuseIfLocked = useCallback(
        (workerId: number) => {
            if (!attendance[workerId]?.lockedAt) {
                setStatusMsg((said) => (said.ofMark ? NOTHING_SAID : said));
                return false;
            }
            setStatusMsg({
                text: 'Відмітку закріпило керівництво - змінити не можна',
                type: 'warning',
                ofMark: true,
            });
            return true;
        },
        [attendance],
    );

    // The mark fields the server accepts, WITHOUT the comment: a toggle must
    // never send one, or it would overwrite the stored note (the backend
    // treats an absent field as "leave it alone").
    const toMarkPayload = useCallback(
        (shiftId: number, workerId: number, data: AttendanceRecord) => ({
            shiftId,
            workerId,
            isPresent: data.isPresent,
            hours: data.hours,
            minutes: data.minutes,
            absenceReason: data.absence_reason,
        }),
        [],
    );

    /**
     * Sends one mark, and deals with the shift having already been submitted.
     *
     * A submitted shift is frozen for its own foreman (assert_can_edit_shift on
     * the server), so the write comes back 409 and the mutation quietly refetches
     * — the switch springs back with no explanation, which reads as a broken
     * tablet. It is what the owner hit: a foreman submitted, then could not mark
     * the director absent and had no idea why (report, 19.08.2026).
     *
     * The way out already existed one button away («Відкликати звіти»), so this
     * offers it at the moment it is wanted instead of leaving it to be found.
     *
     * The gate sits on the SEND rather than at the top of each handler: the
     * optimistic edit is already drawn by then, so accepting simply lets it
     * stand, and no handler has to call itself again to retry.
     */
    /**
     * Says why a mark was refused, when the server is the one refusing.
     *
     * `useUpdateAttendanceMutation` already refetches on error, so a refused
     * mark springs back on its own — and a switch that flips itself back with
     * nothing said reads as a broken tablet, which is how the whole
     * «директора нельзя отметить» report started. A NETWORK failure stays
     * silent on purpose: working offline is a supported state here, a mark made
     * offline waits in the open page and goes out by itself when the link is
     * back, and a message per tap would teach the foreman to ignore messages.
     */
    const reportMarkError = useCallback((error: unknown) => {
        if (error instanceof ApiError)
            setStatusMsg({ text: stationErrorText(error), type: 'error', ofMark: true });
    }, []);

    /**
     * «Зняти відмітку» — the row goes back to «Не відмічено» («Р-5», 20.09.2026).
     *
     * Not the same as marking somebody absent. Until this existed the switch
     * only flipped present against absent, so a person marked by mistake could
     * be recorded as an absence and nothing else — a decision payroll pays out,
     * and one that the merge reads as a foreman's answer about that day.
     *
     * A draft shift only. On a submitted one the mark path already offers
     * «Відкликати і змінити», and offering the same conversation here would put
     * a second recall dialog behind a button whose whole point is that it is one
     * tap; the foreman recalls first, the same way he does to change hours.
     */
    const clearAttendance = useCallback(
        (workerId: number) => {
            if (!currentShiftId || refuseIfLocked(workerId)) return;
            if (shiftStatus === 'closed' || shiftStatus === 'exported') {
                setStatusMsg(ALREADY_HANDED_IN);
                return;
            }
            queryClient.setQueryData<CurrentShift>(foremanKeys.currentShift(), (oldData) =>
                oldData
                    ? {
                          ...oldData,
                          attendances: (oldData.attendances || []).filter(
                              (a) => a.worker_id !== workerId,
                          ),
                      }
                    : oldData,
            );
            clearAttMut.mutate({ shiftId: currentShiftId, workerId }, { onError: reportMarkError });
        },
        [clearAttMut, currentShiftId, queryClient, refuseIfLocked, reportMarkError, shiftStatus],
    );

    /**
     * «Скинути явку» — the whole roster present, nine hours («Р-6», 20.09.2026).
     *
     * The ordinary morning is a full brigade and the panel asked for a tap per
     * name. A reset rather than an «all present» button: it overwrites what is
     * on each row, so a morning marked in the wrong direction is repaired by the
     * same tap. The foreman's own «Моя явка» and any row the director settled
     * are left alone by the server.
     *
     * The confirm is the house two-button `danger` one with no typed word: the
     * act is undone by marking people again, and a typed box on something a
     * foreman may do most mornings teaches him to type past it.
     */
    const markEverybodyPresent = useCallback(() => {
        if (!currentShiftId) return;
        if (shiftStatus === 'closed' || shiftStatus === 'exported') {
            setStatusMsg(ALREADY_HANDED_IN);
            return;
        }
        void (async () => {
            const ok = await confirm({
                title: 'Скинути явку?',
                message:
                    'Усі працівники стануть присутніми по 9 годин - уже проставлені години ' +
                    'та відсутності буде перезаписано. Вашу власну відмітку і ті, що ' +
                    'закріпило керівництво, це не чіпає.',
                confirmLabel: 'Скинути явку',
                danger: true,
            });
            if (!ok) return;
            allPresentMut.mutate(currentShiftId, {
                onSuccess: (data) => showStatus(`Відмічено присутніми: ${data.marked}`, 'success'),
                onError: reportMarkError,
            });
        })();
    }, [allPresentMut, confirm, currentShiftId, reportMarkError, shiftStatus, showStatus]);

    // «ДФ-3» C2: «Ще K ви не чіпали» is the server's count and arrives only
    // with the shift's GET, which a settled mark does not refetch. For a
    // supervisor's book alone, ask again once the taps go quiet; a foreman's
    // marks keep their exact path.
    const undecidedRefresh = useRef<ReturnType<typeof setTimeout> | null>(null);
    useEffect(
        () => () => {
            if (undecidedRefresh.current) clearTimeout(undecidedRefresh.current);
        },
        [],
    );
    const refreshUndecidedCount = useCallback(() => {
        if (undecidedRefresh.current) clearTimeout(undecidedRefresh.current);
        undecidedRefresh.current = setTimeout(() => {
            undecidedRefresh.current = null;
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        }, UNDECIDED_REFRESH_MS);
    }, [queryClient]);
    const markOptions = useMemo(
        () =>
            decidedOnly
                ? { onError: reportMarkError, onSettled: refreshUndecidedCount }
                : { onError: reportMarkError },
        [decidedOnly, refreshUndecidedCount, reportMarkError],
    );

    const sendMark = useCallback(
        (payload: ReturnType<typeof toMarkPayload> & { comment?: string }) => {
            if (shiftStatus !== 'closed' && shiftStatus !== 'exported') {
                updateAttMut.mutate(payload, markOptions);
                return;
            }
            // Restores the server's truth over the optimistic edit: nothing else
            // ever would, and a mark that stays on screen unsent is worse than
            // one that never moved. The kept book first: offline the refetch waits.
            const restore = () => {
                const before = handedInBook.current;
                handedInBook.current = null;
                if (before) queryClient.setQueryData(foremanKeys.currentShift(), before);
                void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
            };

            void (async () => {
                const ok = await confirm({
                    title: 'Зміну вже здано',
                    message:
                        'Щоб виправити явку, звіт треба відкликати у чернетку. ' +
                        'Після правок здайте його ще раз.',
                    confirmLabel: 'Відкликати і змінити',
                });
                if (!ok) {
                    restore();
                    return;
                }
                try {
                    await reopenShiftMut.mutateAsync(payload.shiftId);
                    handedInBook.current = null;
                    updateAttMut.mutate(payload, markOptions);
                    showStatus('Звіт відкликано - не забудьте здати його знову', 'warning');
                } catch (e) {
                    setStatusMsg({ text: stationErrorText(e), type: 'error', ofMark: true });
                    restore();
                }
            })();
        },
        [confirm, markOptions, queryClient, reopenShiftMut, shiftStatus, showStatus, updateAttMut],
    );

    /**
     * Rows that have just been marked, each remembered with the tab it was on
     * when the mark was made — `true` for «Присутні», `false` for «Відсутні».
     *
     * The value is the OLD one deliberately: the roster below judges tab
     * membership by it, so the row holds its place while it is highlighted and
     * only then moves. Attendance still decides where it belongs — this is a
     * delay, not a second rule, and it expires on its own.
     */
    const [lingering, setLingering] = useState<Record<number, boolean>>({});
    const lingerTimers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

    const linger = useCallback((workerId: number, wasPresent: boolean) => {
        const timers = lingerTimers.current;
        const running = timers.get(workerId);
        // A second tap inside the window restarts the clock but keeps the tab
        // the row STARTED on: two taps in a second are one decision being made,
        // and the row must not hop tabs in the middle of it.
        if (running) clearTimeout(running);
        else setLingering((prev) => ({ ...prev, [workerId]: wasPresent }));

        timers.set(
            workerId,
            setTimeout(() => {
                timers.delete(workerId);
                setLingering((prev) => {
                    if (!(workerId in prev)) return prev;
                    // Rebuilt rather than `delete`d: the key is computed, and
                    // a dynamic delete is the one shape the lint rule refuses.
                    const next: Record<number, boolean> = {};
                    for (const [id, wasPresent] of Object.entries(prev)) {
                        if (Number(id) !== workerId) next[Number(id)] = wasPresent;
                    }
                    return next;
                });
            }, LINGER_MS),
        );
    }, []);

    // Every pending timer is cleared on unmount: a foreman who taps a switch
    // and immediately leaves the tab would otherwise get a setState on a gone
    // component, and on a tablet that stays open all shift they accumulate.
    useEffect(() => {
        const timers = lingerTimers.current;
        return () => {
            for (const timer of timers.values()) clearTimeout(timer);
            timers.clear();
        };
    }, []);

    /**
     * «Застосувати до N людей» («Р-27» pass 2): one state for everybody ticked.
     *
     * Each person is written by the same route a single tap uses, drawn
     * optimistically first. The promise resolves once every write has an
     * answer: a refusal comes back in the server's words (invariant 29) and
     * the popup stays open; a network failure is no refusal. Offline the writes
     * wait in the open page, as a single mark does. A mark the director settled
     * is skipped, and the popup says so before the tap.
     */
    const applyToMany = useCallback(
        async (ids: number[], choice: BatchChoice): Promise<BatchOutcome> => {
            if (!currentShiftId) return { refused: 'Зміну ще не відкрито - оновіть сторінку' };
            if (shiftStatus === 'closed' || shiftStatus === 'exported') {
                return { refused: 'Зміну вже здано - спершу відкличте звіт' };
            }
            const open = ids.filter((id) => !attendance[id]?.lockedAt);
            const writes: Promise<unknown>[] = [];
            if (choice.kind === 'clear') {
                const marked = open.filter((id) => attendance[id]);
                queryClient.setQueryData<CurrentShift>(foremanKeys.currentShift(), (oldData) =>
                    oldData
                        ? {
                              ...oldData,
                              attendances: (oldData.attendances || []).filter(
                                  (a) => !marked.includes(a.worker_id),
                              ),
                          }
                        : oldData,
                );
                for (const workerId of marked) {
                    writes.push(clearAttMut.mutateAsync({ shiftId: currentShiftId, workerId }));
                }
            } else {
                for (const workerId of open) {
                    linger(workerId, attendance[workerId]?.isPresent ?? true);
                    let newData: AttendanceRecord | undefined;
                    updateCacheOptimistically(workerId, (current) => {
                        newData =
                            choice.kind === 'present'
                                ? {
                                      ...current,
                                      isPresent: true,
                                      hours: choice.hours,
                                      minutes: choice.minutes,
                                      absence_reason: null,
                                  }
                                : {
                                      ...current,
                                      isPresent: false,
                                      hours: 0,
                                      minutes: 0,
                                      absence_reason: choice.reason,
                                  };
                        return newData;
                    });
                    if (newData) {
                        writes.push(
                            updateAttMut.mutateAsync(
                                toMarkPayload(currentShiftId, workerId, newData),
                            ),
                        );
                    }
                }
            }
            const answers = await Promise.allSettled(writes);
            const refusal = answers.find(
                (a): a is PromiseRejectedResult =>
                    a.status === 'rejected' && a.reason instanceof ApiError,
            );
            return { refused: refusal ? stationErrorText(refusal.reason) : null };
        },
        [
            attendance,
            clearAttMut,
            currentShiftId,
            linger,
            queryClient,
            shiftStatus,
            toMarkPayload,
            updateAttMut,
            updateCacheOptimistically,
        ],
    );

    const toggleAttendance = useCallback(
        (workerId: number) => {
            // Management gets no auto-created row anymore, so a roster entry can
            // have no attendance record at all. The optimistic updater seeds a
            // present-9h default for a missing row, so flipping `current` here
            // would turn the very first tap into an absence. First touch on an
            // unmarked worker therefore records presence; only a real record flips.
            if (refuseIfLocked(workerId)) return;
            const isUnmarked = !attendance[workerId];
            // Before the cache changes under it: an unmarked row sits on
            // «Присутні» (see the roster memo), which is where it has to stay
            // for the moment the highlight lasts.
            linger(workerId, attendance[workerId]?.isPresent ?? true);
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                const newIsPresent = isUnmarked ? true : !current.isPresent;
                newData = {
                    isPresent: newIsPresent,
                    hours: newIsPresent ? 9 : 0,
                    minutes: 0,
                    absence_reason: null,
                    comment: current.comment,
                };
                return newData;
            });
            if (currentShiftId && newData) {
                sendMark(toMarkPayload(currentShiftId, workerId, newData));
            }
        },
        [
            attendance,
            currentShiftId,
            linger,
            refuseIfLocked,
            sendMark,
            toMarkPayload,
            updateCacheOptimistically,
        ],
    );

    const saveComment = useCallback(
        (workerId: number, text: string) => {
            // Only for already-marked workers (the modal enforces it): the
            // optimistic seed would otherwise turn a note into a present-9h mark.
            const current = attendance[workerId];
            if (!current || !currentShiftId || refuseIfLocked(workerId)) return;
            const trimmed = text.trim();
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (record) => {
                newData = { ...record, comment: trimmed || null };
                return newData;
            });
            if (newData) {
                sendMark({
                    ...toMarkPayload(currentShiftId, workerId, newData),
                    // "" deliberately clears the note on the server.
                    comment: trimmed,
                });
            }
        },
        [
            attendance,
            currentShiftId,
            refuseIfLocked,
            sendMark,
            toMarkPayload,
            updateCacheOptimistically,
        ],
    );

    const setAbsenceReasonLocally = useCallback(
        (workerId: number, reason: string) => {
            if (refuseIfLocked(workerId)) return;
            // The other door into «Відсутні»: the reason modal. Same rule, or
            // the row would hold still for the tap that opened the modal and
            // then jump when the reason came back.
            linger(workerId, attendance[workerId]?.isPresent ?? true);
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                newData = {
                    ...current,
                    isPresent: false,
                    hours: 0,
                    minutes: 0,
                    absence_reason: reason,
                };
                return newData;
            });
            if (currentShiftId && newData) {
                sendMark(toMarkPayload(currentShiftId, workerId, newData));
            }
        },
        [
            attendance,
            currentShiftId,
            linger,
            refuseIfLocked,
            sendMark,
            toMarkPayload,
            updateCacheOptimistically,
        ],
    );

    /**
     * The last real number each field held, so an emptied one can be put back.
     *
     * A ref and not state: nothing renders from it, and a render per keystroke
     * on a roster of fifteen is what this screen least needs.
     */
    const lastHours = useRef<Record<number, number>>({});

    const handleHoursChange = useCallback(
        (workerId: number, value: string) => {
            if (refuseIfLocked(workerId)) return;
            updateCacheOptimistically(workerId, (current) => {
                // A value with no digits in it is an empty field, not a zero
                // («Р-7»). `parseInt('')` is NaN and `|| 0` turned «abc», a
                // stray letter or a pasted dash into a person present for no
                // hours — which payroll pays as nothing and the export shows
                // as a worked day.
                const digits = value.replace(/\D/g, '');
                const newHours: number | string =
                    digits === '' ? '' : Math.min(parseInt(digits, 10), 24);
                if (typeof newHours === 'number') lastHours.current[workerId] = newHours;
                return { ...current, hours: newHours };
            });
        },
        [refuseIfLocked, updateCacheOptimistically],
    );

    const handleHoursBlur = useCallback(
        (workerId: number) => {
            if (refuseIfLocked(workerId)) return;
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                // An emptied field is «I cleared it and walked away», never
                // «nought hours» («Р-7», owner 20.09.2026). It used to write 0,
                // so a present person could be stored as present for no time at
                // all — with the switch still on and nothing on screen saying
                // the number had been decided for them. What goes back is what
                // the field last really held, or the plant's nine for a present
                // row nobody has typed a number into yet. A typed «0» is left
                // alone: that one somebody meant.
                const restored =
                    current.hours === ''
                        ? (lastHours.current[workerId] ?? (current.isPresent ? 9 : 0))
                        : current.hours;
                newData = { ...current, hours: restored };
                return newData;
            });
            if (currentShiftId && newData) {
                sendMark(toMarkPayload(currentShiftId, workerId, newData));
            }
        },
        [currentShiftId, refuseIfLocked, sendMark, toMarkPayload, updateCacheOptimistically],
    );

    const handleMinutesChange = useCallback(
        (workerId: number, value: number) => {
            if (refuseIfLocked(workerId)) return;
            let newData: AttendanceRecord | undefined;
            updateCacheOptimistically(workerId, (current) => {
                newData = { ...current, minutes: value };
                return newData;
            });
            if (currentShiftId && newData) {
                sendMark(toMarkPayload(currentShiftId, workerId, newData));
            }
        },
        [currentShiftId, refuseIfLocked, sendMark, toMarkPayload, updateCacheOptimistically],
    );

    const executeCloseShift = useCallback(async () => {
        if (!foremanCode) return;
        // Whatever an earlier press said belongs to that press (invariant 29).
        setHandIn(null);
        setModalConfig({ show: false, type: null });
        showStatus('Збереження…', '');

        const attPayload = Object.entries(attendance).map(([wId, data]) => ({
            worker_id: parseInt(wId),
            is_present: data.isPresent,
            hours: data.hours === '' ? 0 : Number(data.hours),
            minutes: data.minutes || 0,
            absence_reason: data.absence_reason || null,
            // The replay is authoritative for this shift — without the note it
            // would erase what the foreman typed before closing.
            comment: data.comment || null,
        }));

        const payload: SyncShiftPayload = {
            shift_date: todayLocalISO(),
            foreman_code: foremanCode,
            attendances: attPayload,
            work_logs: [],
        };

        try {
            const answer = await syncShiftMut.mutateAsync(payload);
            // The offline branch below marked the shift closed and the success
            // branch did not, so the one case that actually reached the server
            // was the one where the panel kept saying «Зберегти зміну» until a
            // refetch came back. Between those two moments the strip still read
            // «чернетка» — and that gap is what the foreman was reporting.
            queryClient.setQueryData<CurrentShift>(foremanKeys.currentShift(), (old) =>
                old
                    ? {
                          ...old,
                          shift_status: 'closed' as const,
                          submitted_at: new Date().toISOString(),
                      }
                    : old,
            );
            useForemanStore.getState().setSearchQuery('');
            // «ДФ-3» C2: a supervisor's book is told what went in and what did
            // not — a press that handed nobody in must not read as the usual
            // success. A foreman's answer carries neither number.
            if (typeof answer?.handed_in === 'number' && typeof answer.left_out === 'number') {
                setHandIn({
                    shiftId: currentShiftId,
                    handedIn: answer.handed_in,
                    leftOut: answer.left_out,
                });
                showStatus(handInSentence(answer.handed_in, answer.left_out), 'success');
            } else {
                showStatus('Успішно збережено!', 'success');
            }
        } catch (error) {
            // An ApiError means the server ANSWERED: 409 «зміну вже здано», a
            // 422, a 500. None of those is «немає мережі», and none of them may
            // go into the offline queue — the bare `catch` that used to be here
            // queued every one of them, told the foreman «Збережено локально»,
            // optimistically marked the shift closed, and left the queue
            // replaying the same refusal at the server for ever. A shift that
            // was not accepted must not look accepted.
            if (error instanceof ApiError) {
                showStatus(
                    error.status >= 500
                        ? 'Сервер не відповів. Спробуйте здати звіт ще раз.'
                        : stationErrorText(error),
                    'error',
                );
                return;
            }
            try {
                // Through the queue's module, so a replay running on this same
                // page cannot write back a list that misses this report.
                await enqueue(payload);
                queryClient.setQueryData<CurrentShift>(foremanKeys.currentShift(), (old) =>
                    old
                        ? {
                              ...old,
                              shift_status: 'closed' as const,
                              submitted_at: new Date().toISOString(),
                          }
                        : old,
                );
                useForemanStore.getState().setSearchQuery('');
                // The notice at the top of the book takes it from here: it
                // says the report is still on this device until it is sent.
                showStatus(QUEUED_REPORT, 'warning');
            } catch {
                showStatus(KEPT_NOWHERE, 'error');
            }
        }
    }, [
        attendance,
        currentShiftId,
        foremanCode,
        setModalConfig,
        showStatus,
        syncShiftMut,
        queryClient,
    ]);

    /**
     * Takes somebody off the crew — into the archive, with the reason the
     * person at the tablet chose («Ш-3», the owner, 16.10.2026:
     * «ничего не удаляется»). Until then the card also offered the hard delete, which
     * cascaded the person's print journal and freed the payroll number.
     */
    const archiveWorker = async (workerId: number, reason: ArchiveChoice) => {
        try {
            await archiveWorkerMut.mutateAsync({ workerId, reason });
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            showStatus(
                reason === 'duplicate'
                    ? 'Дубль реєстрації переведено в архів. Табельний номер лишається за карткою.'
                    : 'Співробітника переведено в архів. Табельний номер лишається за ним.',
                'success',
            );
        } catch (e) {
            setInfoModalWorker(null);
            setDeleteConfirmWorkerId(null);
            showStatus(`Помилка: ${stationErrorText(e)}`, 'error');
        }
    };

    const availableSpecs = useMemo(() => {
        // Spec chips follow the director's drag-order of «Довідник посад»:
        // each worker carries spec_order from the backend, the chip takes the
        // best rank seen for its spec.
        // Keys are normalized, like everywhere else that groups by post: the DB
        // holds a legacy «Паяльщик» next to a modern `solderer`, and unnormalized
        // those are two chips for one trade — and neither matches the canonical
        // keys MACRO_CATS sorts chips into, so both land under «Інші».
        const specRank = new Map<string, number>();
        crew.forEach((w) => {
            if (!w) return;
            const spec = normalizeRoleKey(w.specialization);
            // UNORDERED_SPEC, not a local 9999: dictionary ranks are
            // DICT_ORDER_BASE + display_order and display_order itself defaults
            // to 9999, so the old literal sorted an unranked post ABOVE a real
            // one at the end of the dictionary. One constant, one meaning.
            const order = w.spec_order ?? UNORDERED_SPEC;
            specRank.set(spec, Math.min(specRank.get(spec) ?? UNORDERED_SPEC, order));
        });
        return Array.from(specRank.keys()).sort(
            (a, b) => (specRank.get(a) ?? UNORDERED_SPEC) - (specRank.get(b) ?? UNORDERED_SPEC),
        );
    }, [crew]);

    /**
     * Which of those posts are management — read off the people wearing them.
     *
     * `is_management` comes from the backend's `management_roles()`, which
     * looks at both the bundle and the post because the two drift. The
     * attendance chips used to decide this from an array of six spec keys kept
     * in the tab, so «Керівництво» could never contain a management post a
     * director invented this morning: it fell into «Інші», next to the
     * packers, on the screen where the plant's day is ticked off.
     */
    const managementSpecs = useMemo(() => {
        const specs = new Set<string>();
        crew.forEach((w) => {
            if (w?.is_management) specs.add(normalizeRoleKey(w.specialization));
        });
        return specs;
    }, [crew]);

    /**
     * The trade of each of those posts, read off the people wearing them the
     * same way («Л-2a», 07.10.2026): the server's group on the post's card, so
     * a post a director made in the welders' group sits under «Зварники» on
     * the chips without a deploy. A post nobody's row names a trade for is
     * absent, and the chips fall back to the post lists of `lib/roles`.
     */
    const tradeOfSpec = useMemo(() => {
        const trades = new Map<string, string>();
        crew.forEach((w) => {
            if (w?.trade_group) trades.set(normalizeRoleKey(w.specialization), w.trade_group);
        });
        return trades;
    }, [crew]);

    /**
     * The roster this foreman is looking at, and how big it would be without
     * the two filters that leave no mark on screen.
     *
     * `inTab` counts everyone the presence tab admits — the tab itself is a
     * visible, deliberate choice. `visible` then drops whoever the post filter
     * or the search box excludes, and BOTH of those are persisted to
     * localStorage: one stray tap on «Групи посад» hid a whole category on that
     * tablet for good, with nothing on screen to say so (owner report,
     * 19.08.2026). The difference between the two numbers is what the header
     * prints.
     */
    const roster = useMemo(() => {
        const inTab = crew.filter((w: WorkerInfo) => {
            if (!w || w.is_hidden) return false;
            const att = attendance[w.id] || { isPresent: true };
            // The tab a row belongs to, with the linger window applied: for
            // ~1.2 s after a mark that is still the tab it was marked FROM.
            const onPresentTab = lingering[w.id] ?? att.isPresent;
            if (!onPresentTab && !showAbsent) return false;
            if (onPresentTab && !showPresent) return false;
            return true;
        });

        const res = inTab.filter((w: WorkerInfo) => {
            // «імʼя, табельний №, стіл» («Р-27» pass 2): the number and the
            // table the person sits at find them as the name always did.
            if (searchQuery) {
                const q = searchQuery.toLowerCase();
                const hay = [w.full_name, w.unique_code, dayByWorker.get(w.id)?.table?.label]
                    .filter(Boolean)
                    .map((part) => String(part).toLowerCase());
                if (!hay.some((part) => part.includes(q))) return false;
            }
            return isPostVisible(activeFilters, w.specialization);
        });

        // Never by attendance. This list used to put unmarked people first,
        // which meant every mark moved the row that had just been touched
        // (owner, 22.08.2026). Whoever still needs deciding is shown by the
        // counter above and by the row's own border, not by its position.
        const visible = res.sort(compareWorkers);

        return { visible, inTab: inTab.length };
    }, [
        crew,
        searchQuery,
        activeFilters,
        attendance,
        showPresent,
        showAbsent,
        lingering,
        dayByWorker,
    ]);

    /**
     * How many people each tab holds — counted from the attendance itself, so
     * the figures are right the instant a switch is flipped even while the row
     * is still sitting on the old tab. The number tells the truth immediately
     * and the row catches up: that is the whole trade this design makes.
     */
    const tabCounts = useMemo(() => {
        let present = 0;
        let absent = 0;
        for (const w of crew) {
            if (!w || w.is_hidden) continue;
            if (attendance[w.id]?.isPresent ?? true) present += 1;
            else absent += 1;
        }
        return { present, absent };
    }, [crew, attendance]);

    // Plain ids rather than the map: the list only asks «is this row the one
    // that just answered», and a Set rebuilt per render buys nothing on a
    // roster this size.
    const justMarked = useMemo(() => Object.keys(lingering).map(Number), [lingering]);

    /**
     * «Повідомити про розбіжність» («Р-23»): the row's draft, sent as it stands.
     *
     * Answers the server's sentence; a refusal is thrown with the server's own
     * words, which the row shows in place.
     */
    const notifyConflict = useCallback(
        async (workerId: number): Promise<string> => {
            const draft = attendance[workerId];
            if (!currentShiftId || !draft) throw new Error('Спершу відмітьте людину');
            const hours = typeof draft.hours === 'number' ? draft.hours : 0;
            const res = await foremanApi.sendConflictNotice(currentShiftId, {
                worker_id: workerId,
                is_present: draft.isPresent,
                hours: draft.isPresent ? hours : 0,
                minutes: draft.isPresent ? draft.minutes : 0,
                absence_reason: draft.isPresent ? null : draft.absence_reason,
            });
            return res.message;
        },
        [attendance, currentShiftId],
    );

    return {
        state: {
            shiftStatus,
            submittedAt,
            statusMsg: visibleStatus,
            attendance,
            currentShiftId,
            decidedOnly,
            undecidedCount,
            handInSummary,
        },
        actions: {
            toggleAttendance,
            clearAttendance,
            markEverybodyPresent,
            handleHoursChange,
            handleHoursBlur,
            handleMinutesChange,
            showStatus,
            executeCloseShift,
            setAbsenceReasonLocally,
            archiveWorker,
            saveComment,
            notifyConflict,
            applyToMany,
        },
        computed: {
            dayByWorker,
            shiftDate: shiftDay?.date,
            me,
            filteredWorkers: roster.visible,
            rosterInTab: roster.inTab,
            availableSpecs,
            managementSpecs,
            tradeOfSpec,
            othersComments,
            othersMarks,
            tabCounts,
            justMarked,
        },
    };
}
