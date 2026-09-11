import { KeyRound } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { adminApi } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { StationPinEditor } from '@/features/workplace/StationPinEditor';

interface DossierStationPinProps {
    workerId: number;
}

/**
 * «Пароль для входу за столом» in the dossier (batch «З», «З-5b»): HR sets or
 * clears the digits a person types at a station, for the person who has no
 * phone or cannot set their own.
 *
 * The caller renders this only for `register_workers`, the right both routes
 * are gated on. Whether the reader may change THIS person is the rank ladder,
 * answered by the server as `editable`, so the card never offers a button the
 * PUT would refuse. Each save is journalled by the server, without the digits.
 */
export default function DossierStationPin({ workerId }: DossierStationPinProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const queryKey = staffKeys.workerStationPin(workerId);

    const state = useQuery({
        queryKey,
        queryFn: () => adminApi.getWorkerStationPin(workerId),
        retry: false,
    });

    const save = useMutation({
        mutationFn: (pin: string | null) => adminApi.setWorkerStationPin(workerId, pin),
        onSuccess: (saved) => {
            queryClient.setQueryData(queryKey, saved);
            toast.success(
                saved.is_set
                    ? 'Пароль для входу за столом збережено'
                    : 'Пароль для входу за столом прибрано',
            );
        },
        onError: (error) => toast.error(stationErrorText(error), 6000),
    });

    return (
        <div className="rounded-lg border border-surface-hover bg-canvas p-4">
            <span className="overline inline-flex items-center gap-2">
                <KeyRound size={16} aria-hidden="true" className="shrink-0" />
                Пароль для входу за столом
            </span>
            <div className="mt-4 border-t border-surface-hover pt-4">
                <StationPinEditor
                    state={state.data}
                    loadError={state.isError ? stationErrorText(state.error) : null}
                    editable={state.data?.editable ?? false}
                    readOnlyReason="Змінити пароль для столу цій людині може лише той, хто вищий за неї рангом."
                    isSaving={save.isPending}
                    onSave={(pin, done) => save.mutate(pin, { onSuccess: done })}
                    onClear={() => save.mutate(null)}
                />
            </div>
        </div>
    );
}
