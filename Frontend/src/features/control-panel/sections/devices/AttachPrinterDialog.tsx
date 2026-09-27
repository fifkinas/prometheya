import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';

import { devicesApi, type AttachResult, type StationDevice } from '@/api/devices.api';
import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal, Select, Skeleton, type SelectOption } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { isPhoneWidth } from './words';

/**
 * The rolls a station printer is made with (printer_admin_service.STATION_ROLLS).
 *
 * Three, not a free pair of millimetres: the roll decides what fits on the
 * label, and the unit sticker was measured on these three. 30 x 20 is first
 * and the default — the roll the owner chose for the unit label on 19.09.2026.
 */
const ROLL_OPTIONS: SelectOption[] = [
    { value: '30x20', label: '30 x 20 мм — як бейджі, для етикеток виробу' },
    { value: '58x40', label: '58 x 40 мм — як «Великі наклейки»' },
    { value: '65x20', label: '65 x 20 мм — вузький рулон' },
];

interface AttachPrinterDialogProps {
    /** The Godex being attached; the dialog is open while this is set. */
    device: StationDevice | null;
    /** The PC it hangs on, named in the title. */
    pcName: string;
    onClose: () => void;
    onAttached: (result: AttachResult) => void;
}

/**
 * «Прикріпити» — «П-11»'s one press («С-3», 27.09.2026).
 *
 * Two things to choose and nothing to type: the table and the roll. The serial
 * is the one the PC reported, so the error the owner met on 19.09 — a serial
 * read off a label and typed into a udev rule — has nowhere to happen.
 *
 * The table list is every assembly table, free ones first. A table that already
 * has a printer is offered with that printer named, because the server may take
 * its card over (a MOCK card of this PC, the plant's `st_1_2`) or refuse with a
 * sentence that names the repair — and only the server can tell the two apart.
 *
 * A bottom sheet on a phone, the same dialog centred on a desk.
 */
export default function AttachPrinterDialog({
    device,
    pcName,
    onClose,
    onAttached,
}: AttachPrinterDialogProps) {
    const [workplaceId, setWorkplaceId] = useState('');
    const [roll, setRoll] = useState('30x20');
    const [error, setError] = useState<string | null>(null);
    const open = device !== null;

    // Only while the sheet is open: the table list is view_production's, and a
    // holder of manage_printers alone would otherwise meet a 403 on a screen
    // that never asked for tables.
    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
        enabled: open,
    });

    const close = () => {
        setWorkplaceId('');
        setError(null);
        onClose();
    };

    const attach = useMutation({
        mutationFn: () => devicesApi.attach(device?.id ?? 0, Number(workplaceId), roll),
        onSuccess: (result) => {
            setWorkplaceId('');
            setError(null);
            onAttached(result);
        },
        onError: (caught) => setError(stationErrorText(caught)),
    });

    // A switched-off table refuses every bind, so a printer attached to it
    // would wait for a table nobody can sit at — it is not offered.
    const assembly = (tables.data ?? []).filter(
        (table) => table.station_kind === 'assembly' && table.is_active,
    );
    const options: SelectOption[] = [
        ...assembly
            .filter((table) => table.printer_id === null)
            .map((table) => ({
                value: String(table.id),
                label: `${table.label_uk} (${table.code})`,
            })),
        ...assembly
            .filter((table) => table.printer_id !== null)
            .map((table) => ({
                value: String(table.id),
                label: `${table.label_uk} (${table.code}) — зараз «${table.printer_label ?? 'принтер'}»`,
            })),
    ];

    const serial = device?.serial ? `, серійний ${device.serial}` : '';

    return (
        <Modal
            isOpen={open}
            onClose={close}
            title={`Прикріпити принтер з ПК «${pcName}»`}
            size="md"
            placement={isPhoneWidth() ? 'bottom' : 'center'}
        >
            <div className="flex flex-col gap-4">
                <p className="m-0 text-sm text-ink-muted">
                    {device?.name ?? 'Принтер'}
                    {serial}. Серійний номер ПК повідомив сам — вводити нічого не треба.
                </p>

                {tables.isPending ? (
                    <Skeleton lines={2} />
                ) : tables.isError ? (
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {stationErrorText(tables.error)}
                    </p>
                ) : options.length === 0 ? (
                    <p className="text-sm text-ink-muted">
                        Немає жодного стола збирання. Додайте стіл у «Виробництво → Столи».
                    </p>
                ) : (
                    <>
                        <Select
                            label="Стіл"
                            options={[{ value: '', label: 'Оберіть стіл' }, ...options]}
                            value={workplaceId}
                            onChange={(e) => {
                                setWorkplaceId(e.target.value);
                                setError(null);
                            }}
                            hint="Якщо картка принтера стола ще без Godex (емуляція), цей принтер займе її місце. Стіл, чию картку тримає інший Godex, сервер не віддасть."
                        />
                        <Select
                            label="Рулон"
                            options={ROLL_OPTIONS}
                            value={roll}
                            onChange={(e) => setRoll(e.target.value)}
                            hint="Рулон можна змінити потім у картці принтера."
                        />
                    </>
                )}

                {error && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {error}
                    </p>
                )}

                <div className="flex flex-wrap justify-end gap-2">
                    <Button variant="ghost" onClick={close}>
                        Скасувати
                    </Button>
                    <Button
                        variant="primary"
                        isLoading={attach.isPending}
                        disabled={workplaceId === ''}
                        onClick={() => attach.mutate()}
                    >
                        Прикріпити до стола
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
