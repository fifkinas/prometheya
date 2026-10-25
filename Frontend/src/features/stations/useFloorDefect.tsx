import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import { ApiError } from '@/api/client';
import { productionApi, type MyTableDefectBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import FloorDefectDialog from './FloorDefectDialog';
import type { FloorDefectKind } from './floorDefect';
import type { StationFeedback } from './LastScanFeedback';
import { stationErrorText } from './stationErrors';

interface UseFloorDefectOptions {
    code: string;
    kind: FloorDefectKind;
    /** The serial the dialog opens with: the table's last scan, if any. */
    lastSerial: string | null;
    setFeedback: (feedback: StationFeedback) => void;
}

interface FloorDefect {
    isOpen: boolean;
    open: () => void;
    /** A scan while the dialog is open: it fills the serial, it records nothing. */
    takeScan: (serial: string) => void;
    dialog: ReactNode;
}

/**
 * «Брак» at a welding, soldering or assembly station («КЯ-1»).
 *
 * The answer lands in the station's feedback card like a scan's: a recorded
 * defect as the durable «Брак записано: …» band, a refusal as the server's
 * sentence, verbatim. A refusal closes the dialog — the server answered, and
 * the card says why; a network failure keeps it open with the reason inside,
 * because nothing was written and the person may press again.
 */
export function useFloorDefect({
    code,
    kind,
    lastSerial,
    setFeedback,
}: UseFloorDefectOptions): FloorDefect {
    const queryClient = useQueryClient();
    const [isOpen, setOpen] = useState(false);
    const [serial, setSerial] = useState('');
    const [error, setError] = useState<string | null>(null);

    const close = () => {
        setOpen(false);
        setError(null);
    };

    const record = useMutation({
        mutationFn: (body: MyTableDefectBody) =>
            productionApi.floorDefect({ ...body, workplace_code: code }),
        onSuccess: (result) => {
            setFeedback({ kind: 'defect', result, at: Date.now() });
            close();
        },
        onError: (failure, body) => {
            const message = stationErrorText(failure);
            if (failure instanceof ApiError) {
                setFeedback({ kind: 'refusal', serial: body.serial, message, at: Date.now() });
                close();
                return;
            }
            setError(message);
        },
        onSettled: () =>
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) }),
    });

    const open = () => {
        setSerial(lastSerial ?? '');
        setError(null);
        setOpen(true);
    };

    const dialog = isOpen ? (
        <FloorDefectDialog
            kind={kind}
            serial={serial}
            onSerialChange={setSerial}
            onClose={close}
            onSubmit={(body) => record.mutate(body)}
            isPending={record.isPending}
            error={error}
        />
    ) : null;

    return { isOpen, open, takeScan: setSerial, dialog };
}
