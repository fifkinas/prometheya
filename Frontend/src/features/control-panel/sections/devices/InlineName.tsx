import { useState } from 'react';

import { Button, Input } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

interface InlineNameProps {
    /** What the line reads now: the given name, else the machine's own. */
    name: string;
    /** The given name alone — the field starts from it, empty when none. */
    value: string;
    /** Muted beside the name when no name was given (a PC's hostname). */
    fallback?: string | undefined;
    /** The field's accessible name, e.g. «Назва ПК station-1». */
    fieldLabel: string;
    /** Resolves on success; a rejection's sentence is shown under the field. */
    onSave: (value: string) => Promise<unknown>;
    canEdit: boolean;
    /** The button's word; «Перейменувати» unless the line is not a name («СК-4»). */
    editLabel?: string | undefined;
    /** The read line's type; a name by default, a quieter line for a detail. */
    lineClassName?: string | undefined;
}

/**
 * A name that becomes its own input where it stands («С-3»).
 *
 * The `WorkplacesCard` idiom rather than a modal: renaming is one field, and a
 * dialog for one field takes the person away from the row they were reading.
 * Enter saves, Escape puts the old name back, and the two buttons do the same
 * for a finger. The server's own sentence stays under the field until the next
 * keystroke — a refusal that flashes and vanishes is a refusal nobody read.
 */
export default function InlineName({
    name,
    value,
    fallback,
    fieldLabel,
    onSave,
    canEdit,
    editLabel = 'Перейменувати',
    lineClassName = 'text-base font-semibold text-ink',
}: InlineNameProps) {
    const [draft, setDraft] = useState<string | null>(null);
    const [error, setError] = useState<string | undefined>(undefined);
    const [saving, setSaving] = useState(false);

    const cancel = () => {
        setDraft(null);
        setError(undefined);
    };

    const save = async () => {
        if (draft === null) return;
        setSaving(true);
        try {
            await onSave(draft.trim());
            cancel();
        } catch (caught) {
            setError(stationErrorText(caught));
        } finally {
            setSaving(false);
        }
    };

    if (draft !== null) {
        return (
            <div className="flex min-w-0 flex-wrap items-start gap-2">
                <div className="min-w-0 flex-1 basis-56">
                    <Input
                        autoFocus
                        inputSize="sm"
                        aria-label={fieldLabel}
                        value={draft}
                        maxLength={80}
                        error={error}
                        placeholder={fallback}
                        onChange={(e) => {
                            setDraft(e.target.value);
                            setError(undefined);
                        }}
                        onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                                e.preventDefault();
                                void save();
                            } else if (e.key === 'Escape') {
                                e.preventDefault();
                                e.stopPropagation();
                                cancel();
                            }
                        }}
                    />
                </div>
                <Button size="sm" isLoading={saving} onClick={() => void save()}>
                    Зберегти
                </Button>
                <Button size="sm" variant="ghost" onClick={cancel}>
                    Скасувати
                </Button>
            </div>
        );
    }

    return (
        <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className={lineClassName}>{name}</span>
            {!value && fallback && fallback !== name && (
                <span className="text-sm text-ink-subtle">{fallback}</span>
            )}
            {canEdit && (
                <Button size="sm" variant="ghost" onClick={() => setDraft(value)}>
                    {editLabel}
                </Button>
            )}
        </span>
    );
}
