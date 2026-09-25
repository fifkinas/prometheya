import { useState } from 'react';

import { Button } from '@/components/ui';
import type { OtherForemanMark } from '@/types';
import { markWords } from '@/TabletApp/components/tabs/otherMarks';

/**
 * «{бригадир} відмітив(ла) інакше» under one roster row («Р-23», 25.09.2026).
 *
 * The second foreman of a date used to learn at 17:00, from a Telegram message,
 * that the first one had handed in something else about the same person. The
 * shift now carries what the other foremen handed in (`others_marks`); the row
 * compares it with its own draft — which only the tablet knows — through
 * `otherMarks.differingMarks`, and draws this line only while they differ. The
 * button tells the other foremen now.
 */

export default function OtherMarkLine({
    personName,
    marks,
    onNotify,
}: {
    personName: string;
    /** Only the marks that differ from the draft — the caller has compared. */
    marks: OtherForemanMark[];
    /** Absent on a read-only view: the line is still drawn, the button is not. */
    onNotify?: (() => Promise<string>) | undefined;
}) {
    const [pending, setPending] = useState(false);
    const [answer, setAnswer] = useState<{ text: string; failed: boolean } | null>(null);

    const notify = async () => {
        if (!onNotify) return;
        setPending(true);
        try {
            setAnswer({ text: await onNotify(), failed: false });
        } catch (error) {
            setAnswer({
                text: error instanceof Error ? error.message : 'Не вдалося надіслати',
                failed: true,
            });
        } finally {
            setPending(false);
        }
    };

    return (
        <div className="flex flex-col gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 flex-col gap-0.5">
                {marks.map((m) => (
                    <p key={`${m.foreman_name}-${String(m.worker_id)}`} className="text-ink">
                        <span className="font-semibold">{m.foreman_name}</span> відмітив(ла) інакше:{' '}
                        {markWords(m)}
                    </p>
                ))}
            </div>
            {answer && !answer.failed ? (
                <p role="status" className="text-xs text-ink-muted">
                    {answer.text}
                </p>
            ) : (
                onNotify && (
                    <div className="flex shrink-0 flex-col items-start gap-1 sm:items-end">
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={pending}
                            isLoading={pending}
                            aria-label={`Повідомити про розбіжність щодо ${personName}`}
                            onClick={() => void notify()}
                        >
                            Повідомити про розбіжність
                        </Button>
                        {answer?.failed && (
                            <p role="alert" className="text-xs text-danger">
                                {answer.text}
                            </p>
                        )}
                    </div>
                )
            )}
        </div>
    );
}
