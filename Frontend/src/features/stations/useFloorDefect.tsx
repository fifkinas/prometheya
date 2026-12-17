import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import { ApiError } from '@/api/client';
import { productionApi, type MyTableDefectBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { SERIAL_RE, shortSerial } from '@/lib/serial';
import FloorDefectDialog from './FloorDefectDialog';
import type { FloorDefectKind } from './floorDefect';
import type { StationFeedback } from './LastScanFeedback';
import { useSittingReset } from './sitting';
import { stationErrorText } from './stationErrors';

/** A whole label serial as its short form; any other read stays as it was read. */
function fieldSerial(serial: string): string {
    return SERIAL_RE.test(serial) && /[1-9]/.test(serial) ? shortSerial(serial) : serial;
}

interface UseFloorDefectOptions {
    code: string;
    kind: FloorDefectKind;
    /** The serial the dialog opens with: the table's last scan, if any. */
    lastSerial: string | null;
    setFeedback: (feedback: StationFeedback) => void;
    /** «Р-27r»: who sits now; the form of a person who left closes with them. */
    sitting?: string | undefined;
}

interface FloorDefect {
    isOpen: boolean;
    open: () => void;
    /** A scan while the dialog is open: it fills the serial, it records nothing. */
    takeScan: (serial: string) => void;
    dialog: ReactNode;
    /**
     * «Р-27w-1»: the same form's state, for the assembly desk, which draws
     * «Брак» as a pane of its own instead of `dialog`.
     */
    serial: string;
    setSerial: (serial: string) => void;
    close: () => void;
    submit: (body: MyTableDefectBody) => void;
    isPending: boolean;
    error: string | null;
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
    sitting = '',
}: UseFloorDefectOptions): FloorDefect {
    const queryClient = useQueryClient();
    const [isOpen, setOpen] = useState(false);
    const [serial, setSerial] = useState('');
    const [error, setError] = useState<string | null>(null);
    useSittingReset(sitting, () => {
        setOpen(false);
        setSerial('');
        setError(null);
    });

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

    // «З-12»: the field shows the number as a person reads it; the dialog
    // pads it back to the ten digits on the way out.
    const open = () => {
        setSerial(lastSerial ? fieldSerial(lastSerial) : '');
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

    return {
        isOpen,
        open,
        takeScan: (scanned) => setSerial(fieldSerial(scanned)),
        dialog,
        serial,
        setSerial,
        close,
        submit: (body) => record.mutate(body),
        isPending: record.isPending,
        error,
    };
}
