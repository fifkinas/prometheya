import type { ReactNode } from 'react';
import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Ban, QrCode, Smartphone, WifiOff } from 'lucide-react';

import { authApi, type AuthResponse, type DeviceStatus } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Button, Card } from '@/components/ui';
import type { NewPhoneWait } from '@/features/auth/hooks/useWorkerAuth';
import { describeSessionFailure } from '@/features/auth/sessionFailure';
import { HelpLink, Screen } from '@/features/auth/UnifiedLogin';

/**
 * The phone a person has not been confirmed on («СК-30», P-58, M2-21 F1).
 *
 * A number and a live code no longer make a session when the person already has
 * a trusted phone: the server holds the code, somebody who can vouch answers
 * (the bound chat, the old phone, the chief), and this screen asks every three
 * seconds whether they have. On a yes the poll's own answer is the login.
 *
 * Every state is a screen of its own, because each one sends the person to do
 * something different: wait, ask the foreman, scan again. The fourth is the one
 * that is easy to get wrong: a poll that failed says nothing about the request,
 * so it must not read as a refusal, and it keeps polling by itself.
 */

/** The contract's suggested interval: 200 polls in the request's ten minutes, under its 240. */
export const NEW_PHONE_POLL_MS = 3000;

const isSettled = (status: DeviceStatus | undefined) =>
    status !== undefined && status.status !== 'pending';

function Frame({
    icon,
    title,
    children,
    action,
}: {
    icon: ReactNode;
    title: string;
    children: ReactNode;
    action: ReactNode;
}) {
    return (
        <Screen>
            <Card padding="lg">
                <div className="mb-4 flex justify-center text-ink-muted">{icon}</div>
                <h1 className="mb-4 text-center text-2xl font-semibold tracking-tight text-ink">
                    {title}
                </h1>
                <div className="mb-6 flex flex-col gap-3 text-center text-base leading-relaxed text-ink-muted">
                    {children}
                </div>
                <div className="flex flex-col gap-3">{action}</div>
                {/* «СК-55», E9: every state of the wait, the refusal included. */}
                <HelpLink />
            </Card>
        </Screen>
    );
}

function BackToForm({ onBack }: { onBack: () => void }) {
    return (
        <Button variant="ghost" className="w-full" onClick={onBack}>
            <ArrowLeft size={16} aria-hidden="true" />
            Назад до входу
        </Button>
    );
}

interface NewPhoneScreenProps {
    wait: NewPhoneWait;
    /** The poll's answer was the finished login: its cookies are already set. */
    onSignedIn: (answer: AuthResponse) => void;
    /** Back to the form; `codeIsDead` when the server said to scan again. */
    onLeave: (codeIsDead: boolean) => void;
}

export default function NewPhoneScreen({ wait, onSignedIn, onLeave }: NewPhoneScreenProps) {
    const poll = useQuery({
        queryKey: authKeys.newPhoneStatus(wait.requestId),
        queryFn: () => authApi.deviceStatus(wait.requestId),
        retry: false,
        // The default pauses a query while the browser says it is offline, and a
        // paused poll has no error: the phone would stand on «hold this page open»
        // with its Wi-Fi off. Seen on the walk, not in a unit test.
        networkMode: 'always',
        staleTime: 0,
        gcTime: 0,
        refetchInterval: (query) => (isSettled(query.state.data) ? false : NEW_PHONE_POLL_MS),
        // The usual path leaves this page for Telegram, and each poll keeps the
        // held code alive while the browser still runs it.
        refetchIntervalInBackground: true,
        // One answer ends the wait: a second poll after a yes hears «expired».
        refetchOnWindowFocus: (query) => !isSettled(query.state.data),
        refetchOnReconnect: (query) => !isSettled(query.state.data),
    });
    const answer = poll.data;

    useEffect(() => {
        if (answer?.status === 'success') onSignedIn(answer);
        // Only the answer decides: the callback is a new function on every render.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [answer]);

    if (answer?.status === 'denied') {
        return (
            <Frame
                icon={<Ban size={40} aria-hidden="true" />}
                title="Вхід відхилено"
                action={<BackToForm onBack={() => onLeave(false)} />}
            >
                <p className="m-0">{answer.detail}</p>
            </Frame>
        );
    }

    if (answer?.status === 'expired') {
        return (
            <Frame
                icon={<QrCode size={40} aria-hidden="true" />}
                title={answer.trusted ? 'Телефон підтверджено' : answer.detail}
                action={<BackToForm onBack={() => onLeave(true)} />}
            >
                {answer.trusted ? (
                    <>
                        <p className="m-0 font-semibold text-ink">{answer.detail}</p>
                        <p className="m-0">
                            Код на екрані вже не діє, але телефон запам'ятано: наступне сканування
                            одразу відкриє кабінет.
                        </p>
                    </>
                ) : (
                    <p className="m-0">
                        Запит більше не чекає на відповідь. Наведіть камеру телефона на код на
                        екрані стола, і запит піде знову.
                    </p>
                )}
            </Frame>
        );
    }

    const line = answer?.status === 'pending' ? answer.line : wait.line;

    if (poll.isError) {
        return (
            <Frame
                icon={<WifiOff size={40} aria-hidden="true" />}
                title="Немає відповіді від сервера"
                action={
                    <>
                        <Button
                            size="xl"
                            isLoading={poll.isFetching}
                            onClick={() => void poll.refetch()}
                        >
                            Перевірити зараз
                        </Button>
                        <BackToForm onBack={() => onLeave(false)} />
                    </>
                }
            >
                <p role="alert" className="m-0 font-semibold text-warning">
                    {describeSessionFailure(poll.error)}
                </p>
                <p className="m-0">
                    Це не відмова: запит чекає далі, а сторінка сама перевіряє його знову.
                </p>
                <p className="m-0">{line}</p>
            </Frame>
        );
    }

    return (
        <Frame
            icon={<Smartphone size={40} aria-hidden="true" />}
            title={answer?.status === 'pending' ? answer.title : wait.title}
            action={<BackToForm onBack={() => onLeave(false)} />}
        >
            <p className="m-0 text-ink">{line}</p>
            <p className="m-0 text-sm text-ink-subtle">
                Тримайте цю сторінку відкритою: щойно запит підтвердять, кабінет відкриється сам.
            </p>
        </Frame>
    );
}
