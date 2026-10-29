import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';

import { ApiError } from '@/api/client';
import { productionApi, type MyTableDefectBody, type StationKind } from '@/api/production.api';
import { Button } from '@/components/ui';
import FloorDefectDialog from '@/features/stations/FloorDefectDialog';
import type { FloorDefectKind } from '@/features/stations/floorDefect';
import { stationErrorText } from '@/features/stations/stationErrors';

const WORK_TABLES: readonly StationKind[] = ['assembly', 'welding', 'soldering'];

interface PhoneFloorDefectProps {
    /** The held table's kind; «Брак» is offered only at the three work tables. */
    kind: StationKind | null;
}

/**
 * «Брак» from the holder's phone («КЯ-1»): the same form as the station's,
 * through `/my-table/defect`, so the table is the caller's own binding and
 * nothing on the wire can point at another bench.
 *
 * The answer stays on the card until the next one: the server's own sentence
 * when the defect was written, its refusal verbatim when it was not.
 */
export function PhoneFloorDefect({ kind }: PhoneFloorDefectProps) {
    const [isOpen, setOpen] = useState(false);
    const [serial, setSerial] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [answer, setAnswer] = useState<{ ok: boolean; text: string } | null>(null);

    const close = () => {
        setOpen(false);
        setError(null);
    };

    const record = useMutation({
        mutationFn: (body: MyTableDefectBody) => productionApi.myTableDefect(body),
        onSuccess: (result) => {
            setAnswer({ ok: true, text: result.message });
            setSerial('');
            close();
        },
        onError: (failure) => {
            const text = stationErrorText(failure);
            if (failure instanceof ApiError) {
                setAnswer({ ok: false, text });
                close();
                return;
            }
            setError(text);
        },
    });

    if (kind === null || !WORK_TABLES.includes(kind)) return null;

    return (
        <>
            {answer && (
                <p
                    role={answer.ok ? 'status' : 'alert'}
                    className={`mt-5 rounded-md border p-3 text-sm font-semibold ${
                        answer.ok
                            ? 'border-warning/30 bg-warning/15 text-warning'
                            : 'border-danger/30 bg-danger/15 text-danger'
                    }`}
                >
                    {answer.text}
                </p>
            )}
            <Button
                variant="danger"
                size="xl"
                className="mt-3"
                onClick={() => {
                    setError(null);
                    setOpen(true);
                }}
            >
                Брак
            </Button>
            {isOpen && (
                <FloorDefectDialog
                    source="phone"
                    kind={kind as FloorDefectKind}
                    serial={serial}
                    onSerialChange={setSerial}
                    onClose={close}
                    onSubmit={(body) => record.mutate(body)}
                    isPending={record.isPending}
                    error={error}
                />
            )}
        </>
    );
}
