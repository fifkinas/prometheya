import { useState } from 'react';
import type { SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { homeApi, type HomeLoginState } from '@/api/home.api';
import { authKeys } from '@/api/queryKeys';
import { Button, Input, useConfirm, useToast } from '@/components/ui';
import { formatKyivDate } from '@/features/workplace/kyivTime';
import { MIN_PASSWORD_LENGTH, PASSWORD_TOO_SHORT } from './passwordRules';
import { whenLabel } from './whenLabel';

/**
 * «Вхід з дому» in «Мій профіль» («СК-45», D5 as amended by P-151 A1), under
 * «Підключити Telegram».
 *
 * Everything this block decides comes from `GET /auth/profile/home-login`: when
 * the PUT would be refused (no chat, no table code today, a changed chat, the
 * plant's switch off) the block draws the server's sentence instead of a button
 * that would fail. Otherwise one password field and one button that names its
 * act. The old password is never asked — a proved phone at the plant is the
 * stronger credential, and this is also the road for a forgotten one.
 *
 * Setting the password signs THIS phone in from home for ninety days, with no
 * press in Telegram (A1); the block then says until when, from the server's
 * `expires_at`. A refused PUT keeps the field and says the server's words
 * (invariant 29).
 */
export default function HomeLoginBlock() {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const [password, setPassword] = useState('');
    const [error, setError] = useState<string | null>(null);
    /** The day this phone's new home session ends, after a PUT the server took. */
    const [signedInUntil, setSignedInUntil] = useState<string | null>(null);

    const state = useQuery({
        queryKey: authKeys.myHomeLogin(),
        queryFn: homeApi.blockState,
        retry: false,
        staleTime: 0,
        gcTime: 0,
    });

    const keep = (next: HomeLoginState) => queryClient.setQueryData(authKeys.myHomeLogin(), next);

    const save = useMutation({
        mutationFn: (value: string) => homeApi.setPassword(value),
        onSuccess: (answer) => {
            keep(answer);
            setPassword('');
            setError(null);
            setSignedInUntil(answer.expires_at);
        },
        onError: (e: Error) => setError(e.message || "Помилка з'єднання з сервером"),
    });

    const switchOff = useMutation({
        mutationFn: homeApi.switchOff,
        onSuccess: (answer) => {
            keep(answer);
            setSignedInUntil(null);
        },
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
    });

    const endOne = useMutation({
        mutationFn: (id: number) => homeApi.endSession(id),
        onSuccess: () => void queryClient.invalidateQueries({ queryKey: authKeys.myHomeLogin() }),
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
    });

    const submit = (e: SyntheticEvent) => {
        e.preventDefault();
        // The route's own floor, said before a request that would spend one of
        // the five writes the server allows in ten minutes.
        if (password.length < MIN_PASSWORD_LENGTH) {
            setError(PASSWORD_TOO_SHORT);
            return;
        }
        save.mutate(password);
    };

    const askSwitchOff = async () => {
        const yes = await confirm({
            title: 'Вимкнути вхід з дому?',
            message:
                'Пароль для входу з дому буде стерто, а всі входи з дому завершено. Щоб увімкнути знову, задайте новий пароль тут, на заводі.',
            confirmLabel: 'Вимкнути',
            danger: true,
        });
        if (yes) switchOff.mutate();
    };

    let body;
    if (state.isPending) {
        body = <p className="m-0 text-sm text-ink-muted">Перевіряємо вхід з дому…</p>;
    } else if (state.isError) {
        body = (
            <>
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {state.error.message}
                </p>
                <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void state.refetch()}
                    isLoading={state.isFetching}
                >
                    Спробувати ще раз
                </Button>
            </>
        );
    } else {
        const data = state.data;
        body = (
            <>
                {/* After a PUT the A1 sentence below says the same and more. */}
                {!signedInUntil && (
                    <p className="m-0 text-sm font-semibold text-ink">
                        {data.enabled
                            ? `Вхід з дому увімкнено${data.set_at ? `, пароль задано ${whenLabel(data.set_at)}` : ''}.`
                            : 'Вхід з дому не увімкнено.'}
                    </p>
                )}
                <p className="m-0 text-xs text-ink-muted">
                    Вдома видно лише виплати, виробіток і профіль. Кожен вхід з іншого пристрою
                    треба підтвердити в Telegram.
                </p>

                {signedInUntil && (
                    <p
                        role="status"
                        className="m-0 rounded-md border border-line bg-surface p-3 text-sm font-semibold text-ink"
                    >
                        {`Вхід з дому увімкнено. Цей телефон пам'ятає вас до ${formatKyivDate(signedInUntil)}.`}
                    </p>
                )}

                {data.available ? (
                    <form onSubmit={submit} className="flex w-full flex-col gap-3">
                        <Input
                            label={
                                data.enabled
                                    ? 'Новий пароль для входу з дому'
                                    : 'Пароль для входу з дому'
                            }
                            type="password"
                            autoComplete="new-password"
                            maxLength={200}
                            hint={`Щонайменше ${MIN_PASSWORD_LENGTH} символів. Не ваш телефон, табельний номер чи ім'я.`}
                            value={password}
                            onChange={(ev) => setPassword(ev.target.value)}
                            disabled={save.isPending}
                            error={error ?? undefined}
                        />
                        <Button
                            type="submit"
                            variant="outline"
                            isLoading={save.isPending}
                            disabled={!password}
                        >
                            {data.enabled ? 'Задати новий пароль' : 'Увімкнути вхід з дому'}
                        </Button>
                    </form>
                ) : (
                    data.reason && (
                        <p className="m-0 text-sm font-semibold text-ink">{data.reason}</p>
                    )
                )}

                {data.enabled && data.sessions.length > 0 && (
                    <div className="flex w-full flex-col gap-2">
                        <p className="overline m-0">Входи з дому</p>
                        <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
                            {data.sessions.map((row) => (
                                <li
                                    key={row.id}
                                    className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2"
                                >
                                    <span className="min-w-0">
                                        <span className="block text-sm font-semibold text-ink">
                                            {row.device_label}
                                        </span>
                                        <span className="block text-xs text-ink-muted">
                                            {`Востаннє ${whenLabel(row.last_seen_at)} · діє до ${formatKyivDate(row.expires_at)}`}
                                        </span>
                                    </span>
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        isLoading={endOne.isPending && endOne.variables === row.id}
                                        onClick={() => endOne.mutate(row.id)}
                                    >
                                        Вийти
                                    </Button>
                                </li>
                            ))}
                        </ul>
                    </div>
                )}

                {data.enabled && (
                    <Button
                        variant="ghost"
                        size="sm"
                        isLoading={switchOff.isPending}
                        onClick={() => void askSwitchOff()}
                    >
                        Вимкнути вхід з дому
                    </Button>
                )}
            </>
        );
    }

    return (
        <section
            aria-label="Вхід з дому"
            className="flex flex-col items-start gap-2 rounded-md border border-line bg-surface-raised p-4"
        >
            <h3 className="m-0 text-sm font-semibold text-ink">Вхід з дому</h3>
            {body}
        </section>
    );
}
