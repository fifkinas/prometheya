import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    productionApi,
    type BindResult,
    type SeatablePerson,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

interface SeatVars {
    code: string;
    workerId: number;
    displace?: boolean;
    /** The sitting the question named (`seat_id`). */
    expected?: number | undefined;
}

/** The sentence a finished seating leaves on screen, naming the table it emptied if any. */
const seatedText = (person: SeatablePerson, table: WorkplaceWithBinding, answer: BindResult) =>
    answer.moved_from
        ? `${person.full_name} за столом «${table.label_uk}». Стіл «${answer.moved_from.label_uk}» звільнено.`
        : `${person.full_name} за столом «${table.label_uk}».`;

/**
 * Seating and releasing a table on somebody's behalf («Р-18»), shared by the
 * panel's «Столи» and the foreman's phone.
 *
 * Both screens run one flow, so it lives once: pick a person → the seat
 * route answers → an occupied table asks, naming who sits there, and the
 * second call carries that sitting, exactly as the phone's own bind does.
 * A table that changed hands between the two calls comes back `occupied`
 * again rather than releasing a stranger, and says so.
 *
 * Releasing asks, like switching a table off: it closes the binding and the
 * person's station session, and nothing on this screen gives them back —
 * they are seated again, by a scan or by this dialog.
 *
 * Refusals (the table's access list, a switched-off table, a hidden person)
 * go to `setFailure` — each screen already shows its route refusals there.
 */
export function useSeating(setFailure: (text: string | null) => void) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();

    const [seating, setSeating] = useState<WorkplaceWithBinding | null>(null);

    // The whole branch: the wall's header, the people board and the dialog's
    // own «зараз за столом» all change with a binding.
    const refresh = () => queryClient.invalidateQueries({ queryKey: productionKeys.all });

    const seat = useMutation({
        mutationFn: ({ code, workerId, displace, expected }: SeatVars) =>
            productionApi.seat(code, workerId, displace, expected),
        onMutate: () => setFailure(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    const release = useMutation({
        mutationFn: (code: string) => productionApi.releaseTable(code),
        onMutate: () => setFailure(null),
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: refresh,
    });

    // `mutateAsync` rejects after `onError` has already said why; the flow
    // only needs to stop.
    const trySeat = async (vars: SeatVars): Promise<BindResult | null> => {
        try {
            return await seat.mutateAsync(vars);
        } catch {
            return null;
        }
    };

    const pick = async (table: WorkplaceWithBinding, person: SeatablePerson) => {
        setSeating(null);
        let answer = await trySeat({ code: table.code, workerId: person.worker_id });
        if (!answer) return;

        if (answer.result === 'occupied') {
            const occupant = answer.occupant;
            const yes = await confirm({
                title: `За столом «${table.label_uk}» зараз ${occupant?.full_name ?? 'інша людина'}`,
                message: `Посадити сюди ${person.full_name}? ${
                    occupant?.full_name ?? 'Той, хто зараз за столом,'
                } звільнить місце - щоб повернутися, треба буде закріпитися знову.`,
                confirmLabel: 'Пересадити',
            });
            if (!yes) return;
            answer = await trySeat({
                code: table.code,
                workerId: person.worker_id,
                displace: true,
                expected: occupant?.seat_id,
            });
            if (!answer) return;
            if (answer.result === 'occupied') {
                setFailure(
                    `За столом «${table.label_uk}» тепер ${
                        answer.occupant?.full_name ?? 'інша людина'
                    }. Відкрийте «Посадити» ще раз і оберіть заново.`,
                );
                return;
            }
        }
        toast.success(seatedText(person, table, answer));
    };

    const free = async (table: WorkplaceWithBinding) => {
        const name = table.binding?.full_name;
        if (!name) return;
        const yes = await confirm({
            title: `Звільнити стіл «${table.label_uk}»?`,
            message: `${name} більше не за цим столом: сканування тут нікому не зараховуватимуться, доки хтось не закріпиться. Повернутися - знову відсканувати наклейку або посадити через «Посадити».`,
            confirmLabel: 'Звільнити стіл',
        });
        if (!yes) return;
        try {
            await release.mutateAsync(table.code);
            toast.success(`Стіл «${table.label_uk}» звільнено: ${name}.`);
        } catch {
            // `onError` has put the reason on screen.
        }
    };

    const busyCode = seat.isPending
        ? seat.variables?.code
        : release.isPending
          ? release.variables
          : undefined;

    return {
        /** The table the seat dialog is open for, or null. */
        seating,
        openSeat: (table: WorkplaceWithBinding) => setSeating(table),
        closeSeat: () => setSeating(null),
        pick,
        free,
        /** The table a seat or release is in flight for — its buttons wait. */
        busyCode,
    };
}
