import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { devicesApi } from '@/api/devices.api';
import { phoneWhere, type PlantPhone } from '@/api/phones.schema';
import { staffKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Collapsible,
    Input,
    Skeleton,
    useConfirm,
    useToast,
} from '@/components/ui';
import NewPhoneRequests from '@/features/auth/NewPhoneRequests';
import { stationErrorText } from '@/features/stations/stationErrors';
import { whenLabel } from '@/features/profile/whenLabel';
import { compareWorkers } from '@/lib/roles';

import LoadFailed from './LoadFailed';

/**
 * «Телефони людей» on «Пристрої» («СК-30»): the new phones waiting for an answer,
 * and every live phone, each with «Забути пристрій». The route filters by the
 * right, the rank and the stealth mask, so this card has nothing to hide itself.
 *
 * The questions stand first and outside the fold, since a person is waiting at a
 * table for them. The list is a hundred rows the day after the first morning, so
 * it is folded, and it says how much of it a filter or the server's cap shows.
 * A poll that fails keeps the list it could not replace, and says so.
 */

/** `plant_phones` stops at this many rows, and a list must admit that. */
const SERVER_CAP = 500;
const REFRESH_MS = 30_000;

const orderKey = (phone: PlantPhone) => ({
    id: phone.worker_id,
    full_name: phone.worker_name,
    spec_order: phone.spec_order,
});

export default function PhonesCard() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [filter, setFilter] = useState('');

    const page = useQuery({
        queryKey: staffKeys.phones(),
        queryFn: () => devicesApi.getPhones(),
        refetchInterval: REFRESH_MS,
    });

    const retry = () => void page.refetch();

    const forget = useMutation({
        // Not paused while the browser says it is offline: a press fails now and
        // says so, it does not fire by itself later when nobody is looking.
        networkMode: 'always',
        mutationFn: (phone: PlantPhone) => devicesApi.forgetPhone(phone.id),
        onSuccess: (_, phone) =>
            toast.success(`${phone.worker_name}: «${phone.label}» забуто, сеанси завершено`, 6000),
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
        onSettled: () => queryClient.invalidateQueries({ queryKey: staffKeys.phones() }),
    });

    const phones = useMemo(
        () =>
            [...(page.data?.phones ?? [])].sort((a, b) => compareWorkers(orderKey(a), orderKey(b))),
        [page.data?.phones],
    );

    const askForget = async (phone: PlantPhone) => {
        const others = phones.some((p) => p.worker_id === phone.worker_id && p.id !== phone.id);
        const ok = await confirm({
            title: `Забути телефон: ${phone.worker_name}?`,
            message: `«${phone.label}» вийде з акаунта, усі сеанси на ньому завершаться. ${
                others
                    ? 'Щоб увійти з нього знову, людині знадобиться підтвердження.'
                    : 'Це її єдиний телефон: перший телефон, з якого вона відсканує код, стане її телефоном без жодного підтвердження.'
            }`,
            confirmLabel: 'Забути пристрій',
            danger: true,
        });
        if (ok) forget.mutate(phone);
    };

    const needle = filter.trim().toLocaleLowerCase('uk');
    const shown = needle
        ? phones.filter((phone) => phone.worker_name.toLocaleLowerCase('uk').includes(needle))
        : phones;

    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Телефони людей"
                subtitle="З яких телефонів можна увійти як ця людина. Новий телефон не отримує сеансу, доки хтось не підтвердить його."
            />
            {page.data ? (
                <div className="flex flex-col gap-4">
                    {page.isError && (
                        <LoadFailed
                            text={`Список телефонів не оновився, показано останній: ${stationErrorText(page.error)}`}
                            onRetry={retry}
                            busy={page.isFetching}
                        />
                    )}
                    <NewPhoneRequests
                        requests={page.data.requests}
                        answerFn={devicesApi.answerPhoneRequest}
                        queryKey={staffKeys.phones()}
                    />
                    {phones.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Жоден телефон ще не прив'язано. Перший вхід людини прив'яже її телефон.
                        </p>
                    ) : (
                        <Collapsible
                            title="Відомі телефони"
                            storageKey="devices_known_phones"
                            badge={
                                <Badge tone="neutral" size="sm">
                                    {phones.length}
                                </Badge>
                            }
                        >
                            <div className="flex flex-col gap-3">
                                <Input
                                    label="Знайти людину"
                                    value={filter}
                                    onChange={(e) => setFilter(e.target.value)}
                                />
                                {(needle || phones.length >= SERVER_CAP) && (
                                    <p className="m-0 text-sm text-ink-muted">
                                        Показано {shown.length} з {phones.length}
                                        {phones.length >= SERVER_CAP
                                            ? `; сервер віддає не більше ${SERVER_CAP}`
                                            : ''}
                                    </p>
                                )}
                                <ul className="m-0 list-none divide-y divide-line p-0">
                                    {shown.map((phone) => (
                                        <li
                                            key={phone.id}
                                            className="flex flex-col gap-2 py-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4"
                                        >
                                            <div className="min-w-0">
                                                <p className="m-0 text-sm font-semibold break-words text-ink">
                                                    {phone.worker_name} — {phoneWhere(phone)}
                                                </p>
                                                <p className="m-0 text-xs text-ink-muted">
                                                    Перший вхід: {whenLabel(phone.first_seen_at)}.
                                                    Востаннє: {whenLabel(phone.last_seen_at)}
                                                </p>
                                                {phone.trusted_word && (
                                                    <p className="m-0 text-xs text-ink-subtle">
                                                        Підтверджено: {phone.trusted_word}
                                                    </p>
                                                )}
                                            </div>
                                            <Button
                                                variant="outline"
                                                size="sm"
                                                className="shrink-0 self-start"
                                                isLoading={
                                                    forget.isPending &&
                                                    forget.variables.id === phone.id
                                                }
                                                disabled={forget.isPending}
                                                onClick={() => void askForget(phone)}
                                            >
                                                Забути пристрій
                                            </Button>
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        </Collapsible>
                    )}
                </div>
            ) : page.isError ? (
                <LoadFailed
                    text={`Список телефонів не завантажився: ${stationErrorText(page.error)}`}
                    onRetry={retry}
                />
            ) : (
                <Skeleton lines={2} className="h-16 w-full" />
            )}
        </Card>
    );
}
