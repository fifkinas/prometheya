import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Card, Input, useConfirm, useToast } from '@/components/ui';
import { formatFullDate } from '@/lib/date';

/**
 * «Пароль планшетів» — the one password every wall tablet trades for its
 * year-long cookie, changeable here instead of a GitHub secret and a deploy
 * (the owner's ask, 28.08.2026).
 *
 * The current password goes in the form, so a stolen management session
 * alone cannot re-key the plant. The emergency door — re-keying without it —
 * is offered from rank 5 («Керівник зміни» and up), and the server enforces
 * the same line, so the gate here is honesty about what pressing the button
 * would do, not the protection itself.
 *
 * In «Система» since «И-1» (18.10.2026); until then the last card of
 * «Принтери». Its three routes (`/admin/kiosk-password`) stayed on
 * MANAGE_SYSTEM — the right that opens «Система» itself — so the move changed
 * where the card is, not who may use it.
 */
export default function KioskPasswordCard({ canEmergencyReset }: { canEmergencyReset: boolean }) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [currentPassword, setCurrentPassword] = useState('');
    const [newPassword, setNewPassword] = useState('');
    // The reset flow replaces the change flow on screen rather than living
    // beside it: two «новий пароль» fields on one card is how somebody types
    // into the wrong one.
    const [emergency, setEmergency] = useState(false);

    const { data: status } = useQuery({
        queryKey: staffKeys.kioskPassword(),
        queryFn: staffApi.getKioskPassword,
    });

    // Invariant 29: the fields empty and the mode resets only after the
    // server said yes — a refused write stays on screen in its own words.
    const afterSaved = (message: string) => {
        setCurrentPassword('');
        setNewPassword('');
        setEmergency(false);
        void queryClient.invalidateQueries({ queryKey: staffKeys.kioskPassword() });
        toast.success(message, 8000);
    };

    const changeMutation = useMutation({
        mutationFn: () => staffApi.changeKioskPassword(currentPassword, newPassword),
        onSuccess: () =>
            afterSaved(
                status?.configured
                    ? 'Пароль планшетів змінено — кожен планшет попросить новий пароль'
                    : 'Пароль встановлено — QR-екран тепер лише за паролем',
            ),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося змінити пароль', 6000),
    });

    const resetMutation = useMutation({
        mutationFn: () => staffApi.resetKioskPassword(newPassword),
        onSuccess: () =>
            afterSaved('Пароль планшетів скинуто — кожен планшет попросить новий пароль'),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося скинути пароль', 6000),
    });

    const askThenReset = async () => {
        const yes = await confirm({
            title: 'Скинути пароль планшетів?',
            message:
                'Поточний пароль перестане діяти, і кожен планшет у цеху попросить новий ' +
                'при наступному розблокуванні.',
            confirmLabel: 'Скинути',
            danger: true,
        });
        if (yes) resetMutation.mutate();
    };

    if (!status) return null;

    const needsCurrent = status.configured && !emergency;
    const tooShort = newPassword.length > 0 && newPassword.length < 4;

    return (
        <Card padding="lg">
            <h3 className="mb-1 text-lg font-semibold tracking-tight text-ink">Пароль планшетів</h3>
            <p className="mb-4 text-sm text-ink-muted">
                {status.configured
                    ? `Пароль встановлено${
                          status.updated_at
                              ? `, востаннє змінювався ${formatFullDate(status.updated_at.slice(0, 10))}`
                              : ''
                      }. Планшет питає його один раз і тримає рік.`
                    : 'Пароль не встановлено — усі планшети і станції заблоковано, доки його не встановлять.'}
            </p>

            <div className="flex max-w-sm flex-col gap-3">
                {needsCurrent && (
                    <Input
                        type="password"
                        label="Поточний пароль"
                        value={currentPassword}
                        onChange={(e) => setCurrentPassword(e.target.value)}
                        autoComplete="off"
                    />
                )}
                <Input
                    type="password"
                    label="Новий пароль"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    autoComplete="off"
                    error={tooShort ? 'Щонайменше 4 символи' : undefined}
                />
            </div>

            {emergency && (
                <p className="mt-3 text-sm text-danger">
                    Аварійне скидання не питає поточний пароль. Кожен планшет попросить новий при
                    наступному розблокуванні.
                </p>
            )}

            <div className="mt-4 flex flex-wrap gap-2">
                {!emergency && (
                    <Button
                        onClick={() => changeMutation.mutate()}
                        isLoading={changeMutation.isPending}
                        disabled={
                            newPassword.length < 4 || (needsCurrent && currentPassword.length === 0)
                        }
                    >
                        {status.configured ? 'Змінити пароль' : 'Встановити пароль'}
                    </Button>
                )}
                {!emergency && status.configured && canEmergencyReset && (
                    <Button variant="outline" onClick={() => setEmergency(true)}>
                        Не знаю поточного пароля
                    </Button>
                )}
                {emergency && (
                    <>
                        <Button
                            variant="danger"
                            onClick={() => void askThenReset()}
                            isLoading={resetMutation.isPending}
                            disabled={newPassword.length < 4}
                        >
                            Скинути і встановити новий
                        </Button>
                        <Button variant="outline" onClick={() => setEmergency(false)}>
                            Скасувати
                        </Button>
                    </>
                )}
            </div>
        </Card>
    );
}
