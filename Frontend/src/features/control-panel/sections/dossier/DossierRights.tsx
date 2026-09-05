import { Clock, KeyRound, ShieldAlert, UserCog } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { adminApi, type WorkerRights } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, useToast } from '@/components/ui';
import PermissionMatrix from '@/features/control-panel/sections/widgets/PermissionMatrix';

interface DossierRightsProps {
    workerId: number;
    /** Whether this dossier is the viewer's own — the password tools hide. */
    isSelf: boolean;
    /** Opens the form that asks for the person's current password first. */
    onChangePassword: () => void;
    /** Whether the viewer is «Директор» or «Програміст» — the server checks too. */
    canResetPassword: boolean;
    onResetPassword: () => void;
    isResettingPassword: boolean;
    /** Whether the viewer holds `assign_roles` — a lower bar than the reset's. */
    canReopenFirstPassword: boolean;
    onReopenFirstPassword: () => void;
    isReopeningFirstPassword: boolean;
}

/** «до 14:35» — the same clock every other panel here prints. */
function untilLabel(iso: string) {
    return new Date(iso).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
}

/**
 * The dossier's «Права» tab: the post's base plus personal checkboxes.
 *
 * Since D1 the post carries the base rights and the person carries the
 * deviations — «в досье огромнейший список прав, поиск, галочки» (owner,
 * 29.08.2026). Each click writes ONE cell through its own PUT, so two open
 * panels cannot silently undo each other and the journal names the right.
 *
 * Every rule arrives as data (`editable`, `refusal`, `locked`,
 * `viewer_permissions`), so a checkbox the server would refuse is grey with
 * the reason under it instead of answering 403 after the click.
 */
export default function DossierRights({
    workerId,
    isSelf,
    onChangePassword,
    canResetPassword,
    onResetPassword,
    isResettingPassword,
    canReopenFirstPassword,
    onReopenFirstPassword,
    isReopeningFirstPassword,
}: DossierRightsProps) {
    const toast = useToast();
    const queryClient = useQueryClient();

    // Fresh per open, like the contacts: rights are edited from two panels
    // and a stale matrix would offer to grant what is already granted.
    const { data: rights, error } = useQuery({
        queryKey: staffKeys.workerRights(workerId),
        queryFn: () => adminApi.getWorkerRights(workerId),
        staleTime: 0,
    });

    const toggleMut = useMutation({
        mutationFn: ({ code, enabled }: { code: string; enabled: boolean }) =>
            adminApi.setWorkerPermission(workerId, code, enabled),
        onSuccess: (res, { code, enabled }) => {
            const { changed, sessions_ended, granted, revoked, effective } = res.data;
            if (changed && granted && revoked && effective) {
                // The answer carries the arrays; writing them into the cache
                // beats refetching a matrix the server just described.
                queryClient.setQueryData<WorkerRights>(
                    staffKeys.workerRights(workerId),
                    (current) => (current ? { ...current, granted, revoked, effective } : current),
                );
            }
            const label = rights?.all_permissions.find((p) => p.code === code)?.label ?? code;
            toast.success(
                enabled
                    ? `Надано право «${label}»`
                    : sessions_ended > 0
                      ? `Знято право «${label}». Активних сесій завершено: ${sessions_ended}`
                      : `Знято право «${label}»`,
            );
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    // Whether the hour to invent a first password is still running — the
    // server's answer, not a comparison made here. A tab left open since the
    // morning holds a stale clock, and the sentence under the button is the
    // only place a director learns which of the two things they are doing.
    const openUntil = rights?.first_password_open_until ?? null;
    const windowRunning = rights?.first_password_open === true;

    return (
        <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4">
            <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                <UserCog size={16} aria-hidden="true" />
                Права доступу
            </span>

            {error ? (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {error.message}
                </p>
            ) : !rights ? (
                <p className="text-sm text-ink-subtle">Завантаження…</p>
            ) : (
                <>
                    <p className="text-sm text-ink">
                        База — за посадою: <b>{rights.role_label}</b>
                    </p>
                    <p className="mb-3 mt-1 text-xs text-ink-muted">
                        Галочки нижче — особисті винятки понад базу чи всупереч їй. Зміна посади
                        знімає їх і повертає людину до бази нової посади.
                    </p>

                    {!rights.editable && rights.refusal && (
                        <p className="mb-3 rounded-md bg-surface-raised px-3 py-2 text-sm text-ink-muted">
                            {rights.refusal}
                        </p>
                    )}

                    <PermissionMatrix
                        rows={rights.all_permissions.map(({ code, label }) => {
                            const checked = rights.effective.includes(code);
                            const isLocked = rights.locked.includes(code);
                            const held = rights.viewer_permissions.includes(code);
                            // Granting needs the right in the viewer's own
                            // hands; taking away does not — the server draws
                            // the same line in set_worker_permission.
                            const unreachable = !checked && !held;
                            return {
                                code,
                                label,
                                checked,
                                disabled:
                                    !rights.editable ||
                                    isLocked ||
                                    unreachable ||
                                    toggleMut.isPending,
                                ...(isLocked
                                    ? {
                                          description:
                                              '«Директор» — аварійний доступ, це право незнімне',
                                      }
                                    : unreachable
                                      ? { description: 'Цього права немає у вас' }
                                      : {}),
                                ...(rights.granted.includes(code)
                                    ? { badge: 'змінено вручну' }
                                    : rights.revoked.includes(code)
                                      ? { badge: 'знято вручну' }
                                      : {}),
                            };
                        })}
                        onToggle={(code, enabled) => toggleMut.mutate({ code, enabled })}
                    />

                    {/* Two doors, and which one is right depends on whether the
                        person still knows their password. Neither is offered on
                        your own dossier: the server refuses both there, and your
                        own password is changed in your own cabinet. */}
                    {!isSelf && rights.long_session && (
                        <div className="mt-4 flex flex-col gap-3 border-t border-line pt-3">
                            {/* Only for an account that has no password yet,
                                which is the only state this route accepts —
                                offering it beside a working credential would be
                                a button whose single answer is 409. The field
                                is optional, so a rolled-back server hides it
                                rather than drawing a control its API lacks. */}
                            {canReopenFirstPassword && rights.has_password === false && (
                                <div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        isLoading={isReopeningFirstPassword}
                                        onClick={onReopenFirstPassword}
                                    >
                                        <Clock size={16} aria-hidden="true" />
                                        Відкрити вікно для пароля
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        {windowRunning && openUntil
                                            ? `Вікно відкрите до ${untilLabel(openUntil)} — людина має ` +
                                              'увійти на сайті за своїм номером телефону і придумати ' +
                                              'пароль. Кнопка відлічує годину заново.'
                                            : 'Людина ще не придумала свій пароль, а година на це минула. ' +
                                              'Відкрийте нову — увійти треба на сайті за своїм номером ' +
                                              'телефону.'}
                                    </p>
                                </div>
                            )}
                            <div>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={onChangePassword}
                                >
                                    <KeyRound size={16} aria-hidden="true" />
                                    Змінити пароль
                                </Button>
                                <p className="mt-2 text-xs text-ink-muted">
                                    Людина вводить свій поточний пароль, а потім новий. Активна
                                    сесія зберігається — виходити з акаунта не доведеться.
                                </p>
                            </div>
                            {canResetPassword && (
                                <div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="danger"
                                        isLoading={isResettingPassword}
                                        onClick={onResetPassword}
                                    >
                                        <ShieldAlert size={16} aria-hidden="true" />
                                        Скинути пароль
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        Якщо пароль забуто або скомпрометовано. Пароль зникає
                                        негайно, усі сесії людини завершуються, а новий вона
                                        придумає сама під час наступного входу.
                                    </p>
                                </div>
                            )}
                        </div>
                    )}
                </>
            )}
        </div>
    );
}
