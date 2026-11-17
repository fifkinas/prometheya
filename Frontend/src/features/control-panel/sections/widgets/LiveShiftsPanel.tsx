import { useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Eye, RotateCcw, Send } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Button, Card, CardHeader, ChipSwap, useConfirm, useToast } from '@/components/ui';
import { useEnteringRows } from '@/hooks/useEnteringRows';
import { shortenName } from '../director.utils';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';

/* Row flash is 600 ms; clear the attribute just after so a later change can
   retrigger the animation by re-adding it. */
const FLASH_CLEAR_MS = 700;

/** A draft whose tablet has recorded at least one autosave. */
const isInProgress = (shift: ShiftLiveStatus) =>
    shift.status === 'draft' && !!shift.last_activity && shift.last_activity !== '-';

/** What the chip says, for `ChipSwap`: a new value cross-fades it. */
const chipKey = (shift: ShiftLiveStatus): string =>
    shift.status === 'closed' || shift.status === 'exported'
        ? 'final'
        : shift.status === 'draft'
          ? isInProgress(shift)
              ? 'filling'
              : 'open'
          : 'none';

/** Status chip = dot + label; the dot carries the status token color. */
function StatusChip({ shift }: { shift: ShiftLiveStatus }) {
    if (shift.status === 'closed' || shift.status === 'exported') {
        return (
            <span className="flex items-center gap-1.5 text-xs font-semibold text-success">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-success" />
                Звіти здано остаточно
            </span>
        );
    }
    if (shift.status === 'draft') {
        // Autosave activity separates «actively filling the panel» from a
        // shift that was merely opened and left untouched.
        return isInProgress(shift) ? (
            <span className="flex items-center gap-1.5 text-xs font-semibold text-accent-text">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent" />
                Бригадир в процесі
            </span>
        ) : (
            <span className="flex items-center gap-1.5 text-xs font-semibold text-accent-text">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-accent" />
                Відкрито
            </span>
        );
    }
    return (
        <span className="flex items-center gap-1.5 text-xs font-semibold text-ink-subtle">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Не починав
        </span>
    );
}

export default function LiveShiftsPanel({
    visibleLiveShifts,
    canSubmitForForeman,
    attDate,
}: {
    visibleLiveShifts: ShiftLiveStatus[];
    /**
     * `override_attendance` — who may write into another person's day. An
     * elite foreman reaches this panel with `access_control_panel` and
     * without that right, and the server refuses him; the button must not be
     * there to tease a 403.
     */
    canSubmitForForeman: boolean;
    /** The day the list answers about — the «Дані за день» picker's value. */
    attDate: string;
}) {
    const navigate = useNavigate();
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();

    const reopenMutation = useMutation({
        mutationFn: (shiftId: number) => directorApi.reopenShift(shiftId),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося відкликати звіт', 6000),
    });

    // «Здати за бригадира». Same endpoint the tablet uses; the server lets a
    // supervisor through for anybody's shift and records who submitted for
    // whom. Exists because a tablet dies mid-shift, or a foreman leaves with
    // the day entered and unsent, and the 17:40 export does not wait.
    const closeMutation = useMutation({
        mutationFn: (shiftId: number) => directorApi.closeShift(shiftId),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося здати зміну', 6000),
    });

    const handleCloseForForeman = async (shift: ShiftLiveStatus) => {
        if (!shift.shift_id) return;
        const ok = await confirm({
            title: `Здати зміну за ${shortenName(shift.foreman_name)}?`,
            message:
                'Зміну буде здано в тому вигляді, в якому бригадир залишив її зараз — ' +
                'явка і виробіток підуть у зведення о 17:40. Бригадир отримає ' +
                'сповіщення в Telegram, що звіт здали за нього, і зможе його відкликати.',
            confirmLabel: 'Здати',
        });
        if (!ok) return;
        try {
            const answer = await closeMutation.mutateAsync(shift.shift_id);
            // A supervisor's book names what went in and what did not, in the
            // words his own tablet uses («ДФ-3» C2); a foreman's answer has no
            // numbers, and the line stays as it was.
            const counts =
                answer.handed_in !== undefined && answer.left_out !== undefined
                    ? `: відміток — ${answer.handed_in}. Типових рядків, які не пішли у звіт, — ${answer.left_out}.`
                    : '';
            toast.success(`Зміну здано за ${shortenName(shift.foreman_name)}${counts}`);
        } catch {
            // onError already said what the server refused, in its own words.
        }
    };

    const handleReopen = async (shift: ShiftLiveStatus) => {
        if (!shift.shift_id) return;
        const ok = await confirm({
            title: `Відкликати звіт: ${shortenName(shift.foreman_name)}?`,
            message:
                'Зміна повернеться у чернетку, бригадир отримає сповіщення в Telegram ' +
                'і має здати звіт повторно.',
            confirmLabel: 'Відкликати',
            danger: true,
        });
        if (!ok) return;
        reopenMutation.mutate(shift.shift_id);
    };

    // «Р-27i» i-3: no entrance on mount — the screen enters as a whole, and a
    // per-row stagger on every switch is what P-126 rules out. A foreman who
    // appears while the list is open enters on his own, with the flash.
    const entering = useEnteringRows(visibleLiveShifts.map((shift) => shift.foreman_id));

    // submitted_at + last_activity form the row's change marker; remember the
    // previous value and flash the rows where it moved. (last_activity is in
    // the stamp so a draft being autosaved flashes too, not only submits.)
    // The comparison lives in the effect — reading the ref during render is a
    // Rules of React violation here.
    const prevStampsRef = useRef<Record<number, string>>({});
    const [flashedIds, setFlashedIds] = useState<ReadonlySet<number>>(() => new Set());
    useEffect(() => {
        const prev = prevStampsRef.current;
        const next: Record<number, string> = {};
        const changed = new Set<number>();
        for (const shift of visibleLiveShifts) {
            const stamp = `${shift.submitted_at}|${shift.last_activity ?? '-'}`;
            next[shift.foreman_id] = stamp;
            const before = prev[shift.foreman_id];
            if (before !== undefined && before !== stamp) {
                changed.add(shift.foreman_id);
            }
        }
        prevStampsRef.current = next;
        if (changed.size === 0) return;
        const raf = requestAnimationFrame(() => setFlashedIds(changed));
        const timer = setTimeout(
            () => setFlashedIds((current) => (current.size === 0 ? current : new Set())),
            FLASH_CLEAR_MS,
        );
        return () => {
            cancelAnimationFrame(raf);
            clearTimeout(timer);
        };
    }, [visibleLiveShifts]);

    return (
        <Card padding="md" className="flex max-h-[450px] min-w-0 flex-col">
            <CardHeader
                title="Статуси бригадирів"
                subtitle={`Бригадирів у списку: ${visibleLiveShifts.length} · за ${new Date(
                    attDate,
                ).toLocaleDateString('uk-UA', {
                    day: '2-digit',
                    month: '2-digit',
                    year: 'numeric',
                })}`}
            />
            {/* No scrollbar-hide: the card is capped at 450px, and a hidden
                scrollbar made a cut list look like a complete one. */}
            <div className="flex flex-col gap-2 overflow-y-auto pr-1">
                {visibleLiveShifts.map((shift) => (
                    <div
                        key={shift.foreman_id}
                        data-flash={flashedIds.has(shift.foreman_id) || undefined}
                        className={`${entering.has(shift.foreman_id) ? 'row-enter ' : ''}flex min-h-[56px] items-center justify-between gap-3 rounded-md border border-line bg-canvas px-4 py-2`}
                    >
                        <div className="flex min-w-0 flex-col">
                            <span className="truncate text-sm font-semibold text-ink">
                                {shortenName(shift.foreman_name)}
                            </span>
                            <span className="truncate text-xs text-ink-subtle">
                                {isInProgress(shift)
                                    ? `Остання дія: ${shift.last_activity}`
                                    : shift.submitted_at !== '-'
                                      ? `Оновлено: ${shift.submitted_at}`
                                      : 'Оновлень немає'}
                            </span>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                            <ChipSwap swapKey={chipKey(shift)}>
                                <StatusChip shift={shift} />
                            </ChipSwap>
                            {/* Only a closed shift can be recalled from here: a
                                draft has nothing to recall, and an exported one
                                belongs to a file on Drive — unlocking a single
                                shift of it would leave the rest of the day
                                frozen and the file half-true. The whole-day
                                unlock in «Зведення та вивантаження» is the way,
                                or its own foreman recalls it from the tablet. */}
                            {/* A draft is the only thing there is to submit:
                                «Не починав» has no shift row yet, and a closed
                                or exported one is already in. */}
                            {canSubmitForForeman && shift.shift_id && shift.status === 'draft' && (
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Здати зміну за бригадира: ${shift.foreman_name}`}
                                    onClick={() => void handleCloseForForeman(shift)}
                                    disabled={closeMutation.isPending}
                                >
                                    <Send size={20} aria-hidden="true" />
                                </Button>
                            )}
                            {shift.shift_id && shift.status === 'closed' && (
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Відкликати звіт: ${shift.foreman_name}`}
                                    onClick={() => void handleReopen(shift)}
                                    disabled={reopenMutation.isPending}
                                >
                                    <RotateCcw size={20} aria-hidden="true" />
                                </Button>
                            )}
                            {shift.shift_id && shift.status !== 'not_started' && (
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label="Переглянути звіт"
                                    onClick={() =>
                                        void navigate(`/read-only-shift/${shift.shift_id}`)
                                    }
                                >
                                    <Eye size={20} aria-hidden="true" />
                                </Button>
                            )}
                        </div>
                    </div>
                ))}
            </div>
        </Card>
    );
}
