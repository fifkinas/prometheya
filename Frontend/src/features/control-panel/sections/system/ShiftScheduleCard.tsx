import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';

/**
 * «Початок зміни» («ТГ-1», 05.11.2026): when the day shift starts and how long
 * before it a person with a linked Telegram is told today's table.
 *
 * The line above the fields is the server's own sum, `notice_at`, so what a save
 * changed stays on screen after the toast has gone and the card cannot disagree
 * with the job. The ranges are not repeated here: the server's sentence for a
 * refused pair is shown under the fields word for word (invariant 29), and the
 * typed values stay until the server says yes. There is no switch to turn the
 * message off, on the owner's word.
 */
export default function ShiftScheduleCard() {
    const queryClient = useQueryClient();
    const toast = useToast();

    const { data, isLoading, isError } = useQuery({
        queryKey: staffKeys.shiftSchedule(),
        queryFn: staffApi.getShiftSchedule,
    });

    // What was typed, or null while a field still shows the stored value.
    const [typedStart, setTypedStart] = useState<string | null>(null);
    const [typedMinutes, setTypedMinutes] = useState<string | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const save = useMutation({
        mutationFn: ({ start, minutes }: { start: string; minutes: number }) =>
            staffApi.setShiftSchedule(start, minutes),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(staffKeys.shiftSchedule(), answer);
            setTypedStart(null);
            setTypedMinutes(null);
            toast.success(
                `Початок зміни ${answer.shift_start}, повідомлення про стіл о ${answer.notice_at}`,
            );
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не зберіг час. Спробуйте ще раз.'),
    });

    const start = typedStart ?? data?.shift_start ?? '';
    const minutesText = typedMinutes ?? (data ? String(data.seat_notice_minutes) : '');
    const minutes = Number(minutesText);
    const unchanged = start === data?.shift_start && minutes === data.seat_notice_minutes;

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (start === '') {
            setFailure('Вкажіть час початку зміни, наприклад 08:45.');
            return;
        }
        if (minutesText.trim() === '' || !Number.isInteger(minutes)) {
            setFailure('Вкажіть кількість хвилин цілим числом, наприклад 30.');
            return;
        }
        save.mutate({ start, minutes });
    };

    return (
        <Card padding="lg">
            <CardHeader title="Початок зміни" />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати початок зміни: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {data && (
                <form onSubmit={submit} className="flex flex-col gap-4">
                    <p className="m-0 text-sm text-ink">
                        Зміна починається о{' '}
                        <span className="font-semibold tabular-nums">{data.shift_start}</span>.
                        Понеділок-субота о{' '}
                        <span className="font-semibold tabular-nums">{data.notice_at}</span> кожен,
                        хто підключив Telegram і має стіл у плані дня, отримує повідомлення зі своїм
                        столом. Якщо план змінять пізніше, людина дізнається за хвилину.
                    </p>
                    <div className="grid gap-3 sm:max-w-xl sm:grid-cols-2">
                        <Input
                            label="Початок зміни"
                            type="time"
                            value={start}
                            onChange={(e) => setTypedStart(e.target.value)}
                        />
                        <Input
                            label="Повідомляти про стіл за N хв до початку"
                            type="number"
                            inputMode="numeric"
                            value={minutesText}
                            onChange={(e) => setTypedMinutes(e.target.value)}
                        />
                    </div>
                    {failure && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {failure}
                        </p>
                    )}
                    <div>
                        <Button type="submit" isLoading={save.isPending} disabled={unchanged}>
                            Зберегти час
                        </Button>
                    </div>
                </form>
            )}
        </Card>
    );
}
