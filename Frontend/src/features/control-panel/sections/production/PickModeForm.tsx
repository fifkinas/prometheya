import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type PickMode } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Switch, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

/**
 * «Вибір виробу на збиранні»: by order and by article, or by order only
 * («У-4», 02.10.2026).
 *
 * The owner: «оба режима сейчас, только заказы — как только я скажу». One
 * switch for the plant, stored beside the idle threshold. Reversible, so no
 * confirmation; what it does to the floor is said under it before it is
 * pressed. An older server that sends no mode leaves the switch disabled
 * rather than guessing.
 */
export default function PickModeForm() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [failure, setFailure] = useState<string | null>(null);

    const settings = useQuery({
        queryKey: productionKeys.settings(),
        queryFn: () => productionApi.getSettings(),
    });
    const mode = settings.data?.assembly_pick_mode;

    const save = useMutation({
        mutationFn: (next: PickMode) => productionApi.setPickMode(next),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(productionKeys.settings(), answer);
            toast.success(
                answer.assembly_pick_mode === 'order'
                    ? 'Столи збирання друкують лише за замовленням.'
                    : 'Столи збирання друкують за замовленням і за виробом.',
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
    });

    return (
        <div className="mt-6 border-t border-line pt-4">
            <Switch
                checked={mode === 'order'}
                disabled={mode === undefined || save.isPending}
                onChange={(on) => save.mutate(on ? 'order' : 'both')}
                label="Друк на збиранні лише за замовленням"
                description={
                    mode === 'order'
                        ? 'Увімкнено: вкладки «За виробом» на столах збирання немає, кожна партія етикеток належить замовленню.'
                        : 'Вимкнено: збирач вибирає замовлення або, як раніше, будь-який виріб. Увімкнення прибере вкладку «За виробом» з усіх столів збирання.'
                }
            />
            {failure && (
                <p role="alert" className="mt-2 text-sm font-semibold text-danger">
                    {failure}
                </p>
            )}
        </div>
    );
}
