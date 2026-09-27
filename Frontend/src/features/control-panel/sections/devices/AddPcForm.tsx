import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { devicesApi } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import type { EnrollmentCode } from '@/api/staff.api';
import { Button, Input } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

/**
 * «Додати ПК», inline under the header that opened it («С-3»).
 *
 * One optional field, so no dialog: the PC names itself on its first poll
 * (its hostname), and the name typed here is only what the site calls it. The
 * printer is not asked for — it is attached when the PC reports it, which is
 * the whole point of «П-11».
 */
export default function AddPcForm({
    onCreated,
    onCancel,
}: {
    onCreated: (code: EnrollmentCode) => void;
    onCancel: () => void;
}) {
    const queryClient = useQueryClient();
    const [label, setLabel] = useState('');
    const [error, setError] = useState<string | undefined>(undefined);

    const add = useMutation({
        mutationFn: () => devicesApi.addPc(label.trim()),
        onSuccess: (code) => {
            setLabel('');
            void queryClient.invalidateQueries({ queryKey: staffKeys.printers() });
            onCreated(code);
        },
        onError: (caught) => setError(stationErrorText(caught)),
    });

    return (
        <form
            className="mb-4 flex flex-wrap items-end gap-2 rounded-md border border-line p-3"
            onSubmit={(e) => {
                e.preventDefault();
                add.mutate();
            }}
        >
            <div className="min-w-0 flex-1 basis-64">
                <Input
                    autoFocus
                    label="Назва ПК на сайті"
                    placeholder="Наприклад, ПК столу збирання 1"
                    value={label}
                    maxLength={80}
                    error={error}
                    hint="Необов'язково. Без назви ПК показується за своїм іменем у мережі, яке він повідомить сам."
                    onChange={(e) => {
                        setLabel(e.target.value);
                        setError(undefined);
                    }}
                />
            </div>
            <Button type="submit" variant="primary" isLoading={add.isPending}>
                Видати код реєстрації
            </Button>
            <Button type="button" variant="ghost" onClick={onCancel}>
                Скасувати
            </Button>
        </form>
    );
}
