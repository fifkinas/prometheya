import { useId, useState } from 'react';

import { Button, Input } from '@/components/ui';

/** What a screen may know about a table PIN: whether there is one, and since when. */
export interface StationPinFacts {
    is_set: boolean;
    set_at: string | null;
}

interface StationPinEditorProps {
    /** Undefined while the first read is in flight. */
    state: StationPinFacts | undefined;
    /** The read failed: the sentence to show in place of the state. */
    loadError: string | null;
    /** False: the state is shown and nothing can be pressed (the rank ladder). */
    editable: boolean;
    /** Why there is nothing to press, when `editable` is false. */
    readOnlyReason?: string;
    isSaving: boolean;
    /** `done` is called once the server took the digits, so the field can be emptied. */
    onSave: (pin: string, done: () => void) => void;
    onClear: () => void;
}

const PIN_SHAPE = /^[0-9]{4,6}$/;

// The date a PIN was set is a plant fact, told in the plant's time: a phone
// that woke up on a foreign carrier must not move it to another day.
const KYIV_DATE = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
});

function formatSetAt(iso: string): string {
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? iso : KYIV_DATE.format(at);
}

/**
 * The table PIN's state and the two things one can do to it (batch «З», «З-5b»).
 *
 * Shared by «Мій профіль» → «Налаштування», where a person sets their own, and
 * by the dossier, where HR sets somebody else's. The callers own the requests
 * and the toasts; this owns the field.
 *
 * The digits are never shown back and never pre-filled: the server keeps only
 * a bcrypt hash, so there is nothing to show, and the field is emptied the
 * moment a save lands. Clearing is not confirmed — it is undone by typing new
 * digits, and a confirmation belongs on what cannot be undone.
 */
export function StationPinEditor({
    state,
    loadError,
    editable,
    readOnlyReason,
    isSaving,
    onSave,
    onClear,
}: StationPinEditorProps) {
    const formId = useId();
    const [pin, setPin] = useState('');
    const valid = PIN_SHAPE.test(pin);

    const submit = (event: { preventDefault: () => void }) => {
        event.preventDefault();
        if (!valid || isSaving) return;
        onSave(pin, () => setPin(''));
    };

    let status: string;
    if (loadError) status = loadError;
    else if (!state) status = 'Завантаження…';
    else if (state.is_set && state.set_at)
        status = `Пароль для столу задано ${formatSetAt(state.set_at)}.`;
    else status = 'Пароль для столу не задано.';

    return (
        <div className="flex flex-col gap-3">
            <p
                className={`m-0 text-sm ${loadError ? 'font-semibold text-danger' : 'text-ink'}`}
                {...(loadError ? { role: 'alert' } : {})}
            >
                {status}
            </p>

            {editable && state && (
                <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-3">
                    <Input
                        label={state.is_set ? 'Новий пароль для столу' : 'Пароль для столу'}
                        type="password"
                        inputMode="numeric"
                        autoComplete="new-password"
                        maxLength={6}
                        inputSize="sm"
                        className="max-w-xs"
                        hint="Від 4 до 6 цифр."
                        value={pin}
                        disabled={isSaving}
                        onChange={(e) => setPin(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))}
                    />
                    <div className="flex flex-wrap gap-2">
                        <Button type="submit" size="sm" disabled={!valid} isLoading={isSaving}>
                            {state.is_set ? 'Змінити пароль для столу' : 'Задати пароль для столу'}
                        </Button>
                        {state.is_set && (
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                disabled={isSaving}
                                onClick={onClear}
                            >
                                Прибрати пароль для столу
                            </Button>
                        )}
                    </div>
                </form>
            )}

            {!editable && state && readOnlyReason && (
                <p className="m-0 text-xs text-ink-subtle">{readOnlyReason}</p>
            )}
        </div>
    );
}
