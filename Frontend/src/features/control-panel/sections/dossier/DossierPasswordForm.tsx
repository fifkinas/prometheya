import { useState, type SyntheticEvent } from 'react';
import { KeyRound } from 'lucide-react';

import { Button, Input, Modal } from '@/components/ui';
import { MIN_PASSWORD_LENGTH, PASSWORD_TOO_SHORT } from '@/features/profile/passwordRules';

interface DossierPasswordFormProps {
    fullName: string;
    /** Sends the pair to the server; the hook closes this form on success. */
    onSubmit: (currentPassword: string, newPassword: string) => void;
    isSaving: boolean;
    onClose: () => void;
}

/**
 * «Змінити пароль» on somebody else's card.
 *
 * The current password is the whole design. It means the person whose password
 * this is has to be standing at the screen typing it — so this is a change the
 * two of them make together, not a credential seized from a menu, and their
 * session survives it. Whoever forgot their password has no business here:
 * «Скинути пароль» is for that, and it is deliberately harder to reach.
 *
 * The repeat field is checked here rather than on the server because the server
 * has nothing to compare against — it is the typist that is being checked, not
 * the payload.
 */
export default function DossierPasswordForm({
    fullName,
    onSubmit,
    isSaving,
    onClose,
}: DossierPasswordFormProps) {
    const [current, setCurrent] = useState('');
    const [next, setNext] = useState('');
    const [repeat, setRepeat] = useState('');
    const [error, setError] = useState<string | null>(null);

    const submit = (e: SyntheticEvent) => {
        e.preventDefault();
        if (next.length < MIN_PASSWORD_LENGTH) {
            setError(PASSWORD_TOO_SHORT);
            return;
        }
        if (next !== repeat) {
            setError('Нові паролі не збігаються');
            return;
        }
        if (next === current) {
            setError('Новий пароль збігається зі старим');
            return;
        }
        setError(null);
        onSubmit(current, next);
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    <KeyRound size={16} aria-hidden="true" />
                    Змінити пароль
                </span>
            }
        >
            <form onSubmit={submit} className="flex flex-col gap-4">
                <p className="text-sm leading-relaxed text-ink-muted">
                    Пароль для <span className="font-semibold text-ink">{fullName}</span>. Спершу
                    поточний - його має ввести сама людина. Сесія при цьому не переривається.
                </p>
                <Input
                    label="Поточний пароль людини"
                    type="password"
                    maxLength={72}
                    autoFocus
                    required
                    disabled={isSaving}
                    value={current}
                    onChange={(e) => setCurrent(e.target.value)}
                />
                <Input
                    label="Новий пароль"
                    type="password"
                    maxLength={72}
                    required
                    disabled={isSaving}
                    value={next}
                    onChange={(e) => setNext(e.target.value)}
                />
                <Input
                    label="Повторіть новий пароль"
                    type="password"
                    maxLength={72}
                    required
                    disabled={isSaving}
                    value={repeat}
                    onChange={(e) => setRepeat(e.target.value)}
                    error={error ?? undefined}
                />
                <Button type="submit" isLoading={isSaving}>
                    Зберегти пароль
                </Button>
                <Button type="button" variant="ghost" onClick={onClose} disabled={isSaving}>
                    Скасувати
                </Button>
            </form>
        </Modal>
    );
}
