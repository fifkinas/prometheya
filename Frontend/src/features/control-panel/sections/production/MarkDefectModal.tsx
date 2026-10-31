import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal, Select, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { serialForPeople } from '@/lib/serial';

interface MarkDefectModalProps {
    serial: string;
    batteryName: string;
    onClose: () => void;
}

/**
 * «Позначити брак» at a desk: a defect seen away from the testing table («К5», «КЯ-4»).
 *
 * The reason and the stage come from the same list the testing table offers
 * (`GET /production/defect-options`). The stage is what decides whose −1 it
 * is («КЯ-3»): a named stage charges whoever did that work on the pack,
 * «ВТК» or no stage charges nobody — so the dialog says that under the field
 * rather than leaving it to be learnt from the payroll.
 */
export default function MarkDefectModal({ serial, batteryName, onClose }: MarkDefectModalProps) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [reason, setReason] = useState('');
    const [stage, setStage] = useState('');

    const options = useQuery({
        queryKey: productionKeys.deskDefectOptions(),
        queryFn: () => productionApi.getDeskDefectOptions(),
    });

    const mark = useMutation({
        mutationFn: () =>
            productionApi.markDefect(serial, {
                defect_reason: reason || null,
                defect_stage: stage || null,
            }),
        onSuccess: (unit) => {
            toast.success(
                `Виріб ${serialForPeople(unit.serial)} позначено як брак і покладено на полицю браку.`,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            onClose();
        },
    });

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title={`Позначити брак: виріб ${serialForPeople(serial)}`}
            description={`«${batteryName}» ляже на полицю браку. Звідти його відкривають на переробку або списують.`}
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant="danger"
                        disabled={!options.data}
                        isLoading={mark.isPending}
                        onClick={() => mark.mutate()}
                    >
                        Позначити брак
                    </Button>
                </div>
            }
        >
            {options.isPending ? (
                <Skeleton lines={3} />
            ) : options.isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(options.error)}
                </p>
            ) : (
                <div className="flex flex-col gap-3">
                    <Select
                        selectSize="sm"
                        label="Причина"
                        value={reason}
                        options={[
                            { value: '', label: 'Причину не вказано' },
                            ...options.data.reasons.map((r) => ({ value: r.code, label: r.code })),
                        ]}
                        onChange={(e) => setReason(e.target.value)}
                    />
                    <Select
                        selectSize="sm"
                        label="Етап, на якому зроблено брак"
                        value={stage}
                        options={[
                            { value: '', label: 'Етап не вказано' },
                            ...options.data.stages.map((s) => ({ value: s, label: s })),
                        ]}
                        hint="Названий етап знімає −1 з того, хто робив цей етап на виробі. «ВТК» або без етапу — ні з кого."
                        onChange={(e) => setStage(e.target.value)}
                    />
                    {mark.isError && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {stationErrorText(mark.error)}
                        </p>
                    )}
                </div>
            )}
        </Modal>
    );
}
