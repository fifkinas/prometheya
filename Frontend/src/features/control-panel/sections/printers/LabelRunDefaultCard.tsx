import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import { authKeys, staffKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';

const HINT =
    'Стільки стоїть у полі «Кількість етикеток», коли відкривають друк за замовленням. Більше можна ввести вручну - до 200 за раз.';

/**
 * «Скільки етикеток пропонувати спочатку» («ДР-7», P-176 D5).
 *
 * The confirm card of a run by order opened with the order's whole remainder
 * held to 200, so an order with thousands left offered 200 labels at once.
 * One plant-wide number now, 10 unless changed here, rides inside the
 * station's orders; the card opens with it, held to what the order still
 * needs. Read by whoever opens «Принтери та формати»; changed only with
 * `manage_system` — for anybody else the number stands as text.
 *
 * The range is the server's: a refused number keeps the stored value on the
 * card and the server's sentence under the field (invariant 29), and what was
 * typed stays there to correct.
 */
export default function LabelRunDefaultCard() {
    const queryClient = useQueryClient();
    const toast = useToast();

    const { data, isLoading, isError } = useQuery({
        queryKey: staffKeys.labelRunDefault(),
        queryFn: staffApi.getLabelRunDefault,
    });
    const { data: session } = useQuery({
        queryKey: authKeys.managementSession(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
    });
    const canEdit = (session?.permissions ?? []).includes('manage_system');

    const [typed, setTyped] = useState<string | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const save = useMutation({
        mutationFn: (quantity: number) => staffApi.setLabelRunDefault(quantity),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(staffKeys.labelRunDefault(), answer);
            setTyped(null);
            toast.success(`Друк за замовленням тепер пропонує ${answer.quantity} спочатку`);
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не зберіг число. Спробуйте ще раз.'),
    });

    const text = typed ?? (data ? String(data.quantity) : '');
    const quantity = /^\d+$/.test(text) ? Number(text) : Number.NaN;
    const unchanged = quantity === data?.quantity;

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (!Number.isInteger(quantity)) {
            setFailure('Вкажіть кількість цілим числом, наприклад 10.');
            return;
        }
        save.mutate(quantity);
    };

    return (
        <Card padding="lg" className="mt-6">
            <CardHeader title="Скільки етикеток пропонувати спочатку" />

            {isLoading && <Skeleton lines={2} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати число: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {data && !canEdit && (
                <div className="flex flex-col gap-1">
                    <p className="m-0 text-sm text-ink">
                        Зараз - <span className="font-semibold tabular-nums">{data.quantity}</span>.
                        Змінити може той, хто має право «Керує системою».
                    </p>
                    <p className="m-0 text-sm text-ink-muted">{HINT}</p>
                </div>
            )}

            {data && canEdit && (
                <form onSubmit={submit} className="flex flex-col gap-3">
                    <div className="sm:max-w-xs">
                        <Input
                            label="Скільки етикеток пропонувати спочатку"
                            type="tel"
                            inputMode="numeric"
                            autoComplete="off"
                            value={text}
                            onChange={(e) =>
                                setTyped(e.target.value.replace(/\D/g, '').slice(0, 3))
                            }
                            hint={HINT}
                        />
                    </div>
                    {failure && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {failure}
                        </p>
                    )}
                    <div>
                        <Button type="submit" isLoading={save.isPending} disabled={unchanged}>
                            Зберегти кількість
                        </Button>
                    </div>
                </form>
            )}
        </Card>
    );
}
