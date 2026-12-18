import { useState, type SyntheticEvent } from 'react';

import { Button, Input } from '@/components/ui';
import type { PostDeletionRequest } from '@/api/staff.api';

/**
 * «Запросити видалення» under one post of the dictionary («Р-16», owner
 * 25.09.2026).
 *
 * A post is never deleted: an accepted request retires it, which keeps
 * everybody wearing it and is undone by «Повернути». Below rank 5 the row's
 * «Вивести» becomes the ask; rank 5 and above answer here, in the row the
 * request is about, rather than on a separate list somebody has to go and
 * open. Every field is one line and saves on one press — no modal for a
 * single field.
 */

/** «25.09 14:30» — the dossier's compact stamp. */
function stamp(iso: string | null): string {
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

/** «25.09» — the answered line needs the day, not the minute. */
function day(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' });
}

export default function PostRequestBand({
    label,
    mayRetire,
    mayEdit,
    open,
    decided,
    asking,
    onCancelAsk,
    onAsk,
    askPending,
    onDecide,
    decidePending,
}: {
    /** The post's name, for the controls' accessible names. */
    label: string;
    /** Rank 5 and above: retires directly and answers the requests. */
    mayRetire: boolean;
    /** The ladder: whether this post stands below the viewer. */
    mayEdit: boolean;
    open: PostDeletionRequest | undefined;
    /** The latest answer of the last 30 days, shown only while nothing is open. */
    decided: PostDeletionRequest | undefined;
    /** The row's «Запросити видалення» was pressed. */
    asking: boolean;
    onCancelAsk: () => void;
    onAsk: (reason: string) => void;
    askPending: boolean;
    onDecide: (request: PostDeletionRequest, accept: boolean, note: string | null) => void;
    decidePending: boolean;
}) {
    const [reason, setReason] = useState('');
    const [declining, setDeclining] = useState(false);
    const [note, setNote] = useState('');

    if (open) {
        const waitLine = !mayRetire
            ? 'Чекає на рішення керівника зміни або директора.'
            : !mayEdit
              ? 'Посада стоїть не нижче за вас - рішення за тим, хто стоїть вище.'
              : null;
        const submitDecline = (e: SyntheticEvent) => {
            e.preventDefault();
            if (note.trim()) onDecide(open, false, note.trim());
        };
        return (
            <div className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
                <p className="text-ink">
                    <span className="font-semibold">Запит на видалення</span> від{' '}
                    {open.requested_by_name}, {stamp(open.created_at)}: {open.reason}
                </p>
                {waitLine && <p className="mt-1 text-xs text-ink-muted">{waitLine}</p>}
                {!waitLine && !declining && (
                    <div className="mt-2 flex flex-wrap gap-2">
                        <Button
                            type="button"
                            size="sm"
                            disabled={decidePending}
                            aria-label={`Прийняти запит і вивести посаду «${label}» з ужитку`}
                            onClick={() => onDecide(open, true, null)}
                        >
                            Прийняти й вивести з ужитку
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={decidePending}
                            onClick={() => setDeclining(true)}
                        >
                            Відхилити
                        </Button>
                    </div>
                )}
                {!waitLine && declining && (
                    <form onSubmit={submitDecline} className="mt-2 flex flex-col gap-2">
                        <Input
                            label="Чому відхилено - автор запиту прочитає це дослівно"
                            value={note}
                            maxLength={300}
                            onChange={(e) => setNote(e.target.value)}
                            autoFocus
                        />
                        <div className="flex flex-wrap gap-2">
                            <Button
                                type="submit"
                                size="sm"
                                variant="outline"
                                disabled={decidePending || !note.trim()}
                            >
                                Відхилити запит
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                    setDeclining(false);
                                    setNote('');
                                }}
                            >
                                Скасувати
                            </Button>
                        </div>
                    </form>
                )}
            </div>
        );
    }

    if (asking) {
        const submitAsk = (e: SyntheticEvent) => {
            e.preventDefault();
            if (reason.trim()) onAsk(reason.trim());
        };
        return (
            <form
                onSubmit={submitAsk}
                className="flex flex-col gap-2 rounded-md border border-line px-3 py-2"
            >
                <Input
                    label="Чому посаду варто прибрати"
                    hint="Запит отримають керівник зміни й директор. Прийнята посада виводиться з ужитку, люди на ній її зберігають."
                    value={reason}
                    maxLength={300}
                    onChange={(e) => setReason(e.target.value)}
                    autoFocus
                />
                <div className="flex flex-wrap gap-2">
                    <Button type="submit" size="sm" disabled={askPending || !reason.trim()}>
                        Надіслати запит
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                            setReason('');
                            onCancelAsk();
                        }}
                    >
                        Скасувати
                    </Button>
                </div>
            </form>
        );
    }

    if (decided) {
        const who = decided.decided_by_name ?? '';
        return (
            <p className="px-1 text-xs text-ink-muted">
                {decided.status === 'accepted'
                    ? `Запит на видалення прийнято ${day(decided.decided_at)}, вирішив(ла) ${who}.`
                    : `Запит на видалення відхилено ${day(decided.decided_at)}, вирішив(ла) ${who}: ${decided.decision_note ?? ''}`}
            </p>
        );
    }

    return null;
}
