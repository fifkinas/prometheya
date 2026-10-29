import { Badge, Button, Modal } from '@/components/ui';
import {
    REASON_LABELS,
    formatMarkClock,
    formatTime,
    markAuthor,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
import { formatFullDate } from '@/lib/date';
import type { LiveAttendanceMark } from '@/api/director.api';

/**
 * «Хто відмітив і о котрій» for one person on one closed day.
 *
 * The HR calendar card has room for a single marker, so it shows the one the
 * merge would take. On a day that is already over, that is the wrong answer to
 * the only question anybody opens an old date to ask. That question is always
 * «чому стільки годин» — and the answer is usually that two foremen wrote two
 * different numbers and nobody has looked since.
 *
 * Everything here is already in `liveAttendance`; nothing is fetched.
 */
export default function DayMarksModal({
    name,
    isoDate,
    marks,
    onOpenCard,
    onClose,
}: {
    name: string;
    /** The day being looked at, ISO. */
    isoDate: string;
    marks: LiveAttendanceMark[];
    /** Offered only when the ladder lets this viewer edit the card. */
    onOpenCard?: (() => void) | undefined;
    onClose: () => void;
}) {
    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Явка за ${formatFullDate(isoDate)}`}
            description={name}
            size="sm"
            {...(onOpenCard
                ? {
                      footer: (
                          <Button
                              variant="secondary"
                              size="lg"
                              className="flex-1"
                              onClick={onOpenCard}
                          >
                              Відкрити картку працівника
                          </Button>
                      ),
                  }
                : {})}
        >
            {marks.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    Цього дня людину не відмічав ніхто. У табелі це нуль годин.
                </p>
            ) : (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">
                    {marks.map((mark) => (
                        <li
                            key={mark.att_id}
                            className="flex flex-col gap-1 rounded-md border border-line bg-surface-raised px-3 py-2"
                        >
                            <span className="flex flex-wrap items-center gap-2">
                                <span className="min-w-0 flex-1 truncate text-sm font-semibold text-ink">
                                    {markAuthor(mark) || 'Невідомо хто'}
                                </span>
                                {/* The hour is dropped, not faked, for marks
                                    made before the column existed — see
                                    e4a9c7b2f651. */}
                                {formatMarkClock(mark.marked_at) && (
                                    <span className="shrink-0 font-mono text-xs text-ink-muted">
                                        {formatMarkClock(mark.marked_at)}
                                    </span>
                                )}
                                {mark.is_present ? (
                                    <Badge tone="success" size="sm">
                                        {formatTime(mark.hours, mark.minutes)}
                                    </Badge>
                                ) : (
                                    <Badge tone="danger" size="sm">
                                        {REASON_LABELS[mark.absence_reason ?? ''] ?? 'Прогул'}
                                    </Badge>
                                )}
                            </span>
                            <span className="flex flex-wrap items-center gap-2 text-xs text-ink-subtle">
                                {mark.is_auto && <span>· проставлено здачею зміни</span>}
                                {mark.is_preliminary && (
                                    <span className="text-accent-text">· чернетка</span>
                                )}
                                {mark.locked_at && (
                                    <span>
                                        · перезаписав{' '}
                                        {mark.locked_by_name
                                            ? shortenName(mark.locked_by_name)
                                            : 'керівник'}
                                    </span>
                                )}
                            </span>
                            {mark.comment && (
                                <span className="text-xs text-ink-muted">«{mark.comment}»</span>
                            )}
                        </li>
                    ))}
                </ul>
            )}

            {marks.length > 1 && (
                <p className="mt-3 mb-0 text-xs text-ink-subtle">
                    Кілька відміток за один день. У табель іде найменша, доки керівництво не
                    перезапише день вручну.
                </p>
            )}
        </Modal>
    );
}
