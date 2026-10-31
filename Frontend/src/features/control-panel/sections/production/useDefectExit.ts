import { useMutation, useQueryClient } from '@tanstack/react-query';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { serialForPeople, shortSerial } from '@/lib/serial';

export type Exit = 'rework' | 'scrap';

/**
 * The two ways off the defect shelf, shared by the shelf and «Знайти виріб» («КЯ-4»).
 *
 * Only one of them asks first. «На переробку» opens another pass and the
 * pack comes back to the welding table — nothing is lost, and a confirmation
 * on it would teach the foreman to click through the one that matters.
 * «Списати» is final: a scrapped serial never scans again, so it asks, in
 * red, for the serial typed back.
 *
 * Success is the pack moving, not the toast: the whole production branch is
 * refreshed, because a rework also moves the stage table and the station that
 * will see the pack next. A refusal is the server's own sentence.
 */
export function useDefectExit() {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();

    const exit = useMutation({
        mutationFn: ({ serial, to }: { serial: string; to: Exit }) =>
            to === 'rework' ? productionApi.rework(serial) : productionApi.scrap(serial),
        onSuccess: (unit, { to }) => {
            toast.success(
                to === 'rework'
                    ? `Виріб ${serialForPeople(unit.serial)} відкрито на повторний прохід.`
                    : `Виріб ${serialForPeople(unit.serial)} списано.`,
            );
        },
        onError: (error) => toast.error(stationErrorText(error)),
        onSettled: () => queryClient.invalidateQueries({ queryKey: productionKeys.all }),
    });

    const rework = (serial: string) => exit.mutate({ serial, to: 'rework' });

    const scrap = async ({ serial, battery_name }: { serial: string; battery_name: string }) => {
        const agreed = await confirm({
            title: `Списати виріб ${serialForPeople(serial)}?`,
            message: `«${battery_name}» зникне з полиці браку назавжди: списаний номер більше не сканується і на переробку не повертається.`,
            confirmLabel: 'Списати',
            danger: true,
            // «З-12»: typed back as the label prints it, «2808».
            requireText: shortSerial(serial),
        });
        if (agreed) exit.mutate({ serial, to: 'scrap' });
    };

    /** The serial in flight and where it is going, for the buttons' spinners. */
    const busy = exit.isPending ? exit.variables : undefined;

    return { rework, scrap, busy };
}
