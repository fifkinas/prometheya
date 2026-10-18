import { useId, useState } from 'react';

import { Button, Input } from '@/components/ui';
import { plural } from '@/lib/plural';
import {
    EXTENSION_MAX_DAYS,
    EXTENSION_MIN_DAYS,
    REASON_MAX_LENGTH,
    readExtension,
    type TrialExtension,
} from '@/lib/trialProgress';

/**
 * «Продовжити стажування» — the two fields of the third answer («Э-2»).
 *
 * One component behind both doors, the tablet's question and the office's
 * list, so the two cannot ask for the extension in two different ways. Inline
 * rather than a dialog: the tablet's question is already one, and on «Люди» a
 * row that opens two fields under itself keeps the person it is about in view.
 *
 * No confirmation on submit: the extension changes nothing about the person —
 * the post, the rate and the internship dates stay — and the question comes
 * back by itself after the days, so the act is its own undo.
 */
export default function ExtendTrialForm({
    defaultDays,
    busy,
    size = 'md',
    onSubmit,
    onCancel,
}: {
    /** The post's own length, held to 1…30 by the server. */
    defaultDays: number;
    busy: boolean;
    size?: 'md' | 'lg';
    onSubmit: (extension: TrialExtension) => void;
    onCancel: () => void;
}) {
    const [daysText, setDaysText] = useState(String(defaultDays));
    const [reason, setReason] = useState('');
    const hintId = useId();
    const read = readExtension(daysText, reason);
    // The button names the number as soon as the number is right, so the
    // reason is the one thing left to type.
    const days = Number(daysText);
    const daysValid =
        Number.isInteger(days) && days >= EXTENSION_MIN_DAYS && days <= EXTENSION_MAX_DAYS;

    return (
        <form
            className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-3"
            aria-label="Продовження стажування"
            onSubmit={(e) => {
                e.preventDefault();
                if (read.extension) onSubmit(read.extension);
            }}
        >
            <div className="flex flex-wrap gap-3">
                <div className="w-full max-w-[160px]">
                    <Input
                        label="На скільки робочих днів"
                        type="number"
                        inputMode="numeric"
                        min={EXTENSION_MIN_DAYS}
                        max={EXTENSION_MAX_DAYS}
                        step={1}
                        inputSize={size}
                        value={daysText}
                        onChange={(e) => setDaysText(e.target.value)}
                    />
                </div>
                <div className="min-w-[200px] flex-1">
                    <Input
                        label="Причина"
                        inputSize={size}
                        maxLength={REASON_MAX_LENGTH}
                        placeholder="Наприклад: ще не паяє самостійно"
                        value={reason}
                        aria-describedby={hintId}
                        onChange={(e) => setReason(e.target.value)}
                    />
                </div>
            </div>
            <p id={hintId} className="text-sm text-ink-muted">
                {read.problem ??
                    'Людина лишається на стажерській посаді; питання повернеться, щойно буде відмічено стільки днів.'}
            </p>
            <div className="flex flex-wrap justify-end gap-2">
                <Button
                    type="button"
                    variant="ghost"
                    size={size}
                    disabled={busy}
                    onClick={onCancel}
                >
                    Скасувати
                </Button>
                <Button
                    type="submit"
                    variant="primary"
                    size={size}
                    disabled={!read.extension}
                    isLoading={busy}
                >
                    {daysValid
                        ? `Продовжити на ${days} ${plural(days, 'день', 'дні', 'днів')}`
                        : 'Продовжити стажування'}
                </Button>
            </div>
        </form>
    );
}
