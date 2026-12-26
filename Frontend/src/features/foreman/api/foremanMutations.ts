import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '@/api/client';
import { foremanApi, type ForemanMoveBody, type ForemanMoveKind } from '@/api/foreman.api';
import type { SyncShiftPayload, TaskType } from '@/types';
import { foremanKeys } from '@/api/queryKeys';
import type { TraineeAnswer } from '@/lib/traineePick';
import type { TrialExtension } from '@/lib/trialProgress';
import type { ArchiveChoice } from '@/lib/workerStatus';

export const useUpdateAttendanceMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        // Paused offline on purpose («АУ-1»): run at once it would fail, and the refetch
        // would draw the server's old value over every mark made without a link.
        networkMode: 'online',
        mutationFn: ({
            shiftId,
            workerId,
            isPresent,
            hours,
            minutes,
            absenceReason,
            comment,
        }: {
            shiftId: number;
            workerId: number;
            isPresent: boolean;
            hours: number | string;
            minutes: number;
            absenceReason?: string | null;
            /** Omitted on mark toggles — only the comment modal sends it. */
            comment?: string;
        }) =>
            foremanApi.updateAttendance(
                shiftId,
                workerId,
                isPresent,
                hours,
                minutes,
                absenceReason,
                comment,
            ),
        // The dashboard applies this change optimistically before the server
        // answers. On success that is exactly right (no refetch churn), but a
        // rejection — a 409 after the supervisor closed the shift — used to
        // leave the tablet showing marks the server never accepted, with no
        // poll to ever correct it. Refetching restores the server's truth.
        onError: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

/**
 * «Зняти відмітку»: the row goes back to «Не відмічено» («Р-5»).
 *
 * `onSettled`, not `onSuccess`: the dashboard drops the row from its cache
 * before the server answers, so a refusal — a locked day, a shift somebody
 * closed a second ago — has to bring it back, and a success has to confirm
 * that the row really is gone rather than leave the screen believing it.
 */
export const useClearAttendanceMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        // Paused offline on purpose, as in `useUpdateAttendanceMutation` («АУ-1»).
        networkMode: 'online',
        mutationFn: ({ shiftId, workerId }: { shiftId: number; workerId: number }) =>
            foremanApi.clearAttendance(shiftId, workerId),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

/**
 * «Скинути явку» («Р-6»): the whole roster present, nine hours.
 *
 * No optimistic edit: this writes as many rows as the brigade has, and drawing
 * a full roster of marks the server may refuse — a locked day, a shift somebody
 * closed — would put the tablet a whole morning out of step with the truth.
 * The refetch is what shows the result.
 */
export const useMarkEverybodyPresentMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        // Paused offline on purpose, as in `useUpdateAttendanceMutation` («АУ-1»).
        networkMode: 'online',
        mutationFn: (shiftId: number) => foremanApi.markEverybodyPresent(shiftId),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

export const useAddWorkLogMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (params: {
            shiftId: number;
            workerId: number;
            orderId: number | null;
            batteryName: string;
            taskType: TaskType;
            amount: number;
            timePeriod: string;
            isDefect?: boolean;
            defectReason?: string | null;
            defectStage?: string | null;
        }) => foremanApi.addWorkLog(params),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

export const useDeleteWorkLogMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (logId: number) => foremanApi.deleteWorkLog(logId),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

/**
 * «Відкликати звіти» from the tablet: the shift returns to draft for corrections.
 *
 * Offline it fails at once («АУ-1»): held, the foreman's correction stood on
 * the screen with nothing said, while the report on the device kept the old one.
 */
export const useReopenShiftMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        networkMode: 'always',
        mutationFn: (shiftId: number) => foremanApi.reopenShift(shiftId),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

/**
 * «Зберегти зміну». A failure without an answer is what sends the report into
 * the offline queue (`executeCloseShift`), so the call must run and fail even
 * while the browser says offline («АУ-1»): held, it never failed, the report
 * was never queued, and a reload lost it.
 */
export const useSyncShiftMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        networkMode: 'always',
        mutationFn: (payload: SyncShiftPayload) => foremanApi.syncShift(payload),
        onSuccess: () => {
            // On a successful close, refresh the shift status in the UI automatically
            void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
        },
    });
};

// «Ш-3»: the archive, the only way a person leaves the roster.
export const useArchiveWorkerMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        // `reason` rides along instead of a second mutation: the two reasons
        // differ in what the journal says, not in what the roster has to do
        // afterwards.
        mutationFn: ({ workerId, reason }: { workerId: number; reason: ArchiveChoice }) =>
            foremanApi.archiveWorker(workerId, reason),
        onSuccess: () => {
            // Refresh the worker list automatically
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
        },
    });
};

/**
 * A foreman's answer to «ким тепер буде цей стажер».
 *
 * Invalidates the roster as well as the question list: the post is what every
 * list orders people by (invariant 28), so a promotion moves the person in the
 * attendance tab standing behind this modal.
 */
/**
 * What both endings of a trial period have to refetch afterwards.
 *
 * On failure too, and deliberately: a 409 means somebody else answered, and
 * the refetch is what takes the question off this screen instead of leaving it
 * arguing with a closed row. `workers()` matters to both endings for two
 * different reasons — a promotion moves the person in a roster ordered by post
 * (invariant 28), and a failed trial takes them out of it altogether.
 */
const refetchAfterAnswering = (queryClient: ReturnType<typeof useQueryClient>) => () => {
    void queryClient.invalidateQueries({ queryKey: foremanKeys.traineePromotions() });
    void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
    void queryClient.invalidateQueries({ queryKey: foremanKeys.currentShift() });
};

export const useResolveTraineePromotionMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ promotionId, answer }: { promotionId: number; answer: TraineeAnswer }) =>
            foremanApi.resolveTraineePromotion(promotionId, answer),
        onSettled: refetchAfterAnswering(queryClient),
    });
};

/**
 * The other ending: «Не пройшов стажування» («К-N16»).
 *
 * A hook of its own rather than an optional argument on the one above, and not
 * only for tidiness: the two calls answer with different payloads — one names
 * the new post, this one names no post at all — and a single mutation would
 * hand every caller a union it has to narrow before it can say anything.
 */
export const useFailTraineePromotionMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (promotionId: number) => foremanApi.failTraineePromotion(promotionId),
        onSettled: refetchAfterAnswering(queryClient),
    });
};

/**
 * The third ending: «Продовжити стажування» («Э-2»). The same refetch as the
 * other two — the answered question drops off the modal, and the roster's
 * «3 з 5» restarts at «0 з N».
 */
export const useExtendTraineePromotionMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({
            promotionId,
            extension,
        }: {
            promotionId: number;
            extension: TrialExtension;
        }) => foremanApi.extendTraineePromotion(promotionId, extension),
        onSettled: refetchAfterAnswering(queryClient),
    });
};

/**
 * «Записати видачу» / «Записати повернення» («Ж-4b»).
 *
 * Only a success refreshes «Мої рухи»: a refused write must never look done
 * (invariant 29). Nothing is queued for replay — the server answers a retry
 * within a minute with the row it already wrote, so pressing again is the way.
 * Pressed offline it is refused now («АУ-1»): held, it was written by itself
 * when the link came back, on top of the one entered again by hand.
 */
export const useRecordWarehouseMoveMutation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        networkMode: 'always',
        mutationFn: ({ kind, body }: { kind: ForemanMoveKind; body: ForemanMoveBody }) =>
            foremanApi.recordWarehouseMove(kind, body),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: foremanKeys.myMoves() });
        },
        // No answer is not «not written»: the server may have written it and
        // lost the reply. «Мої рухи» is read again so the list can say which.
        onError: (error) => {
            if (!(error instanceof ApiError)) {
                void queryClient.invalidateQueries({ queryKey: foremanKeys.myMoves() });
            }
        },
    });
};
