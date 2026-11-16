import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { Card, CardHeader, Skeleton, Switch, useToast } from '@/components/ui';
import { formatFullDate } from '@/lib/date';

/**
 * «Вхід з дому для працівників» («СК-45», P-125 D4): the plant's one switch for
 * the door from home. Off by default; `manage_system`, the right its route checks.
 *
 * The switch shows the server's state only: a flip waits for the answer and a
 * refused one leaves it where it was, with the server's sentence under it
 * (invariant 29). No confirmation: off is undone by on, and the passwords stay —
 * only the live home sessions end, and their people sign in again.
 */
export default function HomeLoginSwitchCard() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [failure, setFailure] = useState<string | null>(null);

    const { data, isLoading, isError } = useQuery({
        queryKey: staffKeys.homeLoginSwitch(),
        queryFn: staffApi.getHomeLoginSwitch,
    });

    const flip = useMutation({
        mutationFn: (enabled: boolean) => staffApi.setHomeLoginSwitch(enabled),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(staffKeys.homeLoginSwitch(), answer);
            toast.success(
                answer.enabled
                    ? 'Вхід з дому для працівників увімкнено'
                    : 'Вхід з дому для працівників вимкнено',
            );
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не змінив вхід з дому. Спробуйте ще раз.'),
    });

    return (
        <Card padding="lg">
            <CardHeader title="Вхід з дому для працівників" />

            {isLoading && <Skeleton lines={2} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати, чи увімкнено вхід з дому: сервер не відповів. Оновіть
                    сторінку.
                </p>
            )}

            {data && (
                <div className="flex flex-col gap-3">
                    <Switch
                        checked={data.enabled}
                        disabled={flip.isPending}
                        onChange={(next) => flip.mutate(next)}
                        label={data.enabled ? 'Увімкнено' : 'Вимкнено'}
                        description="Працівник, який задав пароль у «Мій профіль» на заводі, бачить з дому свої виплати й виробіток. Вимкнення закриває всі входи з дому одразу; паролі лишаються."
                    />
                    {data.updated_by && data.updated_at && (
                        <p className="m-0 text-xs text-ink-muted">
                            Востаннє змінив(ла) {data.updated_by},{' '}
                            {formatFullDate(data.updated_at.slice(0, 10))}
                        </p>
                    )}
                    {failure && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {failure}
                        </p>
                    )}
                </div>
            )}
        </Card>
    );
}
