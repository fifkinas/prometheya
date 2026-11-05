import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import {
    phoneWhere,
    type OwnPhone,
    type PhoneAnswer,
    type PhoneRequest,
} from '@/api/phones.schema';
import { authKeys } from '@/api/queryKeys';
import { Badge, Button, Collapsible, Skeleton, useConfirm, useToast } from '@/components/ui';
import { useLeaveSession } from '@/features/auth/hooks/useLogout';

import { whenLabel } from './whenLabel';

/**
 * The person's known phones in «Пристрої» («СК-30»): which phones may sign in as
 * them, and the question a new phone asks. The sessions below this block are a
 * different list: a phone outlives every session opened on it, and forgetting one
 * ends them all.
 *
 * The buttons follow the server's two gates, and the screen only mirrors them.
 * The question is put to a trusted phone alone, because the phone under question
 * must not vouch for itself. Another phone may be forgotten only from a trusted
 * one past its first 2 h («СК-35»); the phone in hand always may. Inside those 2 h
 * the question stays on screen with the time it can be answered, because buttons
 * the server would refuse teach a person nothing.
 *
 * Draws nothing for an account with no phones: management signs in by password,
 * and a table's session is refused the route with 403.
 */

/** A waiting old phone has to see the question without reopening the tab. */
const REFRESH_MS = 30_000;

/** Before a press that takes the person's chat with the phone it stands on («СК-39»). */
const WILL_UNBIND =
    "Разом із ним відв'яжеться Telegram — підключити знову можна з телефону, якому система довіряє.";
const UNBOUND = "Telegram відв'язано разом із ним.";

function PhoneRow({
    phone,
    canForget,
    isForgetting,
    isBusy,
    onForget,
}: {
    phone: OwnPhone;
    canForget: boolean;
    isForgetting: boolean;
    isBusy: boolean;
    onForget: (phone: OwnPhone) => void;
}) {
    return (
        <li
            className={`flex flex-col items-start gap-3 rounded-md border p-3 sm:flex-row ${
                phone.is_current ? 'border-accent/40 bg-accent/5' : 'border-line bg-surface'
            }`}
        >
            <div className="w-full min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold break-words text-ink">
                        {phone.label}
                    </span>
                    {phone.is_current && (
                        <Badge tone="accent" size="sm">
                            Цей телефон
                        </Badge>
                    )}
                    {phone.state === 'pending' && (
                        <Badge tone="warning" size="sm">
                            Чекає підтвердження
                        </Badge>
                    )}
                </div>
                <div className="mt-1 text-xs text-ink-muted">
                    {phone.state === 'revoked'
                        ? `${phone.revoked_reason ?? 'Забуто'}: ${whenLabel(phone.revoked_at)}`
                        : `Востаннє: ${whenLabel(phone.last_seen_at)}`}
                </div>
                <div className="text-xs text-ink-subtle">
                    Перший вхід: {whenLabel(phone.first_seen_at)}
                </div>
                {phone.place && <div className="text-xs text-ink-subtle">Де: {phone.place}</div>}
                {phone.state === 'trusted' && phone.trusted_word && (
                    <div className="text-xs text-ink-subtle">
                        Підтверджено: {phone.trusted_word}
                    </div>
                )}
            </div>
            {canForget && (
                <Button
                    variant="outline"
                    size="sm"
                    isLoading={isForgetting}
                    disabled={isBusy}
                    onClick={() => onForget(phone)}
                >
                    Забути пристрій
                </Button>
            )}
        </li>
    );
}

function PhoneQuestion({
    request,
    pressed,
    isBusy,
    onAnswer,
}: {
    request: PhoneRequest;
    pressed: PhoneAnswer | null;
    isBusy: boolean;
    onAnswer: (request: PhoneRequest, choice: PhoneAnswer) => void;
}) {
    return (
        <li className="flex flex-col gap-3 rounded-md border border-warning/40 bg-warning/10 p-3">
            <div className="min-w-0">
                <p className="m-0 text-sm font-semibold text-ink">Новий телефон просить доступ</p>
                <p className="m-0 mt-1 text-sm break-words text-ink">{phoneWhere(request)}</p>
                <p className="m-0 text-xs text-ink-muted">Запит: {whenLabel(request.asked_at)}</p>
            </div>
            <p className="m-0 text-sm text-ink-muted">
                «Замінити телефон»: працюватиме лише новий, цей вийде з акаунта. «Додати другий»:
                працюватимуть обидва.
            </p>
            <div className="flex flex-wrap gap-2">
                <Button
                    size="sm"
                    isLoading={pressed === 'replace'}
                    disabled={isBusy}
                    onClick={() => onAnswer(request, 'replace')}
                >
                    Замінити телефон
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    isLoading={pressed === 'add'}
                    disabled={isBusy}
                    onClick={() => onAnswer(request, 'add')}
                >
                    Додати другий
                </Button>
                <Button
                    size="sm"
                    variant="ghost"
                    isLoading={pressed === 'deny'}
                    disabled={isBusy}
                    onClick={() => onAnswer(request, 'deny')}
                >
                    Ні, це не я
                </Button>
            </div>
        </li>
    );
}

function PhoneWaiting({ request, canAnswerAt }: { request: PhoneRequest; canAnswerAt: string }) {
    return (
        <li className="flex flex-col gap-3 rounded-md border border-warning/40 bg-warning/10 p-3">
            <div className="min-w-0">
                <p className="m-0 text-sm font-semibold text-ink">Новий телефон просить доступ</p>
                <p className="m-0 mt-1 text-sm break-words text-ink">{phoneWhere(request)}</p>
                <p className="m-0 text-xs text-ink-muted">Запит: {whenLabel(request.asked_at)}</p>
            </div>
            <p className="m-0 text-sm text-ink">
                Відповісти з цього телефону можна {whenLabel(canAnswerAt)}. Раніше — через
                керівника.
            </p>
        </li>
    );
}

export default function KnownPhones() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const leave = useLeaveSession();

    const phones = useQuery({
        queryKey: authKeys.myPhones(),
        queryFn: authApi.getPhones,
        staleTime: 0,
        gcTime: 0,
        retry: false,
        refetchInterval: REFRESH_MS,
    });

    // The profile too: «Мої дані» says the chat went with a phone, and says it at once.
    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: authKeys.myPhones() });
        void queryClient.invalidateQueries({ queryKey: authKeys.myProfile() });
    };

    const forget = useMutation({
        // Not paused while the browser says it is offline: a press fails now and
        // says so, it does not fire by itself later when nobody is looking.
        networkMode: 'always',
        mutationFn: (phone: OwnPhone) => authApi.forgetPhone(phone.id),
        onSuccess: (result, phone) => {
            // The cookie went in this same response: there is no list left to read.
            if (result.ended_self) {
                leave(
                    `Цей телефон забуто — його сеанси завершено.${result.chat_gone ? ` ${UNBOUND}` : ''}`,
                );
                return;
            }
            refresh();
            toast.success(
                `«${phone.label}» забуто, його сеанси завершено${result.chat_gone ? `. ${UNBOUND}` : ''}`,
                6000,
            );
        },
        // A phone that went elsewhere meanwhile goes with the refetch.
        onError: (e: Error) => {
            refresh();
            toast.error(e.message || "Помилка з'єднання з сервером", 6000);
        },
    });

    const answer = useMutation({
        networkMode: 'always',
        mutationFn: ({ request, choice }: { request: PhoneRequest; choice: PhoneAnswer }) =>
            authApi.answerPhoneRequest(request.request_id, choice),
        onSuccess: (result) => {
            if (result.ended_self) {
                leave(
                    `Телефон замінено — цей телефон вийшов з акаунта.${result.chat_gone ? ` ${UNBOUND}` : ''}`,
                );
                return;
            }
            refresh();
            if (result.result === 'denied') toast.success('Вхід з нового телефону відхилено', 6000);
            else
                toast.success(
                    result.replaced > 0
                        ? `Новий телефон підтверджено, старих телефонів забуто: ${result.replaced}${result.chat_gone ? `. ${UNBOUND}` : ''}`
                        : 'Новий телефон підтверджено, працюють обидва',
                    6000,
                );
        },
        // A request that died or was answered elsewhere goes with the refetch.
        onError: (e: Error) => {
            refresh();
            toast.error(e.message || "Помилка з'єднання з сервером", 6000);
        },
    });

    if (phones.isPending) return <Skeleton lines={2} className="h-16 w-full" />;

    // A table's session has no phones of its own to show; the route says so.
    if (phones.isError && phones.error instanceof ApiError && phones.error.status === 403) {
        return null;
    }

    // Nothing ever came back. A refetch that failed keeps the list it has, below:
    // the person came here to act on a phone, and the 30 s poll must not take the
    // buttons away over one lost answer.
    if (!phones.data) {
        return (
            <div className="flex flex-col items-start gap-2">
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    Список телефонів не завантажився: {phones.error?.message}
                </p>
                <Button variant="outline" size="sm" onClick={() => void phones.refetch()}>
                    Завантажити ще раз
                </Button>
            </div>
        );
    }

    const { devices, requests, can_answer: canAnswer, can_answer_at: canAnswerAt } = phones.data;
    if (devices.length === 0 && requests.length === 0) return null;

    const live = devices.filter((phone) => phone.state !== 'revoked');
    const ended = devices.filter((phone) => phone.state === 'revoked');
    const trustedCount = live.filter((phone) => phone.state === 'trusted').length;
    const busy = forget.isPending || answer.isPending;
    // The anchor in another hand: from the anchor itself a replace moves the chat to
    // the new phone, and a warning there would be untrue.
    const replaceTakesTheChat = devices.some((phone) => phone.binds_telegram && !phone.is_current);

    const askForget = async (phone: OwnPhone) => {
        const after =
            trustedCount > 1
                ? 'Щоб увійти з нього знову, знадобиться підтвердження.'
                : 'Це ваш єдиний телефон: перший телефон, з якого відскановують код після цього, стане вашим без жодного підтвердження.';
        const chat = phone.binds_telegram ? ` ${WILL_UNBIND}` : '';
        const ok = await confirm({
            title: phone.is_current ? 'Забути цей телефон?' : `Забути «${phone.label}»?`,
            message: phone.is_current
                ? `Ви вийдете з акаунта просто зараз, і всі сеанси на цьому телефоні завершаться. ${after}${chat}`
                : `Усі сеанси на цьому телефоні завершаться. ${after}${chat}`,
            confirmLabel: 'Забути пристрій',
            danger: true,
        });
        if (ok) forget.mutate(phone);
    };

    const onAnswer = async (request: PhoneRequest, choice: PhoneAnswer) => {
        if (choice === 'replace') {
            const ok = await confirm({
                title: 'Замінити цей телефон новим?',
                message: `Працюватиме лише «${request.label}». Цей телефон і всі інші ваші телефони вийдуть з акаунта, їхні сеанси завершаться.${replaceTakesTheChat ? ` ${WILL_UNBIND}` : ''}`,
                confirmLabel: 'Замінити телефон',
                danger: true,
            });
            if (!ok) return;
        }
        answer.mutate({ request, choice });
    };

    const row = (phone: OwnPhone) => (
        <PhoneRow
            key={phone.id}
            phone={phone}
            canForget={phone.state === 'trusted' && (canAnswer || phone.is_current)}
            isForgetting={forget.isPending && forget.variables?.id === phone.id}
            isBusy={busy}
            onForget={(p) => void askForget(p)}
        />
    );

    return (
        <section aria-label="Телефони" className="flex flex-col gap-3">
            <h3 className="m-0 text-base font-semibold tracking-tight text-ink">Телефони</h3>

            {phones.isError && (
                <div className="flex flex-col items-start gap-2">
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        Список не оновився: {phones.error.message}
                    </p>
                    <Button
                        variant="outline"
                        size="sm"
                        isLoading={phones.isFetching}
                        onClick={() => void phones.refetch()}
                    >
                        Оновити
                    </Button>
                </div>
            )}

            {requests.length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">
                    {requests.map((request) =>
                        canAnswerAt ? (
                            <PhoneWaiting
                                key={request.request_id}
                                request={request}
                                canAnswerAt={canAnswerAt}
                            />
                        ) : (
                            <PhoneQuestion
                                key={request.request_id}
                                request={request}
                                pressed={
                                    answer.isPending &&
                                    answer.variables.request.request_id === request.request_id
                                        ? answer.variables.choice
                                        : null
                                }
                                isBusy={busy}
                                onAnswer={(r, choice) => void onAnswer(r, choice)}
                            />
                        ),
                    )}
                </ul>
            )}

            {!canAnswer && (
                <p className="m-0 text-sm text-ink-muted">
                    {canAnswerAt
                        ? `Цей телефон довірений лише сьогодні: відповісти на запит чи забути інший телефон можна ${whenLabel(canAnswerAt)}.`
                        : 'Цей вхід не з підтвердженого телефону: відповісти на запит чи забути інший телефон можна лише зі знайомого.'}
                </p>
            )}

            {live.length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">{live.map(row)}</ul>
            )}

            {ended.length > 0 && (
                <Collapsible
                    title="Забуті й відхилені"
                    storageKey="profile_ended_phones"
                    badge={
                        <Badge tone="neutral" size="sm">
                            {ended.length}
                        </Badge>
                    }
                >
                    <ul className="m-0 flex list-none flex-col gap-2 p-0">{ended.map(row)}</ul>
                </Collapsible>
            )}
        </section>
    );
}
