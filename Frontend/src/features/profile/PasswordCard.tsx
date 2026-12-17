import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { authKeys, foremanKeys } from '@/api/queryKeys';
import { Button, Input, useToast } from '@/components/ui';

import { MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, passwordFormError } from './passwordRules';

/**
 * «Змінити пароль» — the door that was missing («Р-10», the owner, 20.09.2026).
 *
 * The route has existed since 28.08.2026, and until now exactly one screen
 * reached it: the curtain a director-issued password raises. Somebody who
 * simply wanted to replace their own password — because they typed it in front
 * of a colleague, or because a phone went missing — had to ask a director to
 * change it for them, which hands the new one to two people again.
 *
 * Same route, deliberately. The alternative was a second endpoint doing one
 * thing, and the rules of what it accepts live in `passwordRules` so this form
 * and the curtain cannot start disagreeing about them.
 *
 * Drawn only when the server says this account signs in with a password
 * (`profile.password_login`). «Мій профіль» is mounted in the worker cabinet
 * as well as in the three panels, and offering a QR-only worker a form the
 * route answers with «Пароль мають лише облікові записи керівництва» would be
 * a control that exists to refuse.
 */
export default function PasswordCard() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [current, setCurrent] = useState('');
    const [next, setNext] = useState('');
    const [repeat, setRepeat] = useState('');
    const [error, setError] = useState<string | null>(null);

    const change = useMutation({
        mutationFn: () => foremanApi.changePin(current, next),
        onSuccess: (answer) => {
            setCurrent('');
            setNext('');
            setRepeat('');
            setError(null);
            // The count comes from the server because the server is what ended
            // them, and «інші пристрої завершено» with no number is the kind of
            // reassurance nobody can check.
            const ended = answer.ended ?? 0;
            toast.success(
                ended > 0
                    ? `Пароль змінено. Інших пристроїв завершено: ${ended}.`
                    : 'Пароль змінено. Інших пристроїв не було.',
            );
            // The device list behind this modal is now shorter, and the
            // response re-minted this browser's cookie, so the session answer
            // every panel reads is a version behind.
            void queryClient.invalidateQueries({ queryKey: authKeys.myDevices() });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.session() });
        },
        // In place rather than a toast: the form stays on screen with what was
        // typed, and «Поточний пароль невірний» belongs beside the field it is
        // about, not in a corner for three seconds.
        onError: (err: Error) => setError(err.message || 'Не вдалося змінити пароль'),
    });

    const submit = () => {
        const wrong = passwordFormError(next, repeat, current, 'поточного');
        if (wrong) {
            setError(wrong);
            return;
        }
        setError(null);
        change.mutate();
    };

    return (
        <section className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-4">
            <div>
                <h3 className="m-0 text-sm font-semibold text-ink">Пароль для входу</h3>
                <p className="m-0 mt-0.5 text-xs text-ink-muted">
                    Той, який ви вводите разом із табельним номером. Після зміни всі інші пристрої
                    вийдуть із системи - цей залишиться.
                </p>
            </div>
            <form
                className="flex flex-col gap-3"
                onSubmit={(e) => {
                    e.preventDefault();
                    submit();
                }}
            >
                <Input
                    label="Поточний пароль"
                    type="password"
                    autoComplete="current-password"
                    value={current}
                    maxLength={MAX_PASSWORD_LENGTH}
                    onChange={(e) => setCurrent(e.target.value)}
                />
                <Input
                    label="Новий пароль"
                    type="password"
                    autoComplete="new-password"
                    hint={`Щонайменше ${MIN_PASSWORD_LENGTH} символів. Нікому не називайте його.`}
                    value={next}
                    maxLength={MAX_PASSWORD_LENGTH}
                    onChange={(e) => setNext(e.target.value)}
                />
                <Input
                    label="Новий пароль ще раз"
                    type="password"
                    autoComplete="new-password"
                    value={repeat}
                    maxLength={MAX_PASSWORD_LENGTH}
                    onChange={(e) => setRepeat(e.target.value)}
                />
                {error && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {error}
                    </p>
                )}
                <Button
                    type="submit"
                    className="self-start"
                    isLoading={change.isPending}
                    disabled={!current || !next || !repeat}
                >
                    Змінити пароль
                </Button>
            </form>
        </section>
    );
}
