import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { devicesApi } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Select, useToast } from '@/components/ui';
import { APPROXIMATE_PREVIEW_NOTE } from '@/components/ui/LabelPreview';
import { stationErrorText } from '@/features/stations/stationErrors';

import { stickerSent } from './words';

/** A machine the sticker may go to: every active printer card the page knows. */
export interface StickerPrinter {
    code: string;
    label_uk: string;
}

/**
 * «Надрукувати наклейку на ПК» («ПГ-4», P-168 D5): one sticker «ПК столу · {pc}»
 * on a printer the person picks, opened under the PC's row.
 *
 * Inline, not a dialog: one choice and one press, under the row whose name it
 * prints. The picture is the server's, drawn from the very items the print
 * sends, so what is approved here is what comes off the roll. A roll too narrow
 * for the line answers in the server's sentence, in place of the picture, and
 * «Надрукувати» stays off until a picture is there.
 */
export default function PcSticker({
    agentId,
    printers,
    preferred,
    onClose,
}: {
    agentId: number;
    printers: readonly StickerPrinter[];
    /** The PC's own printer card, when it has one: the machine beside the box. */
    preferred: string | null;
    onClose: () => void;
}) {
    const toast = useToast();
    const first =
        preferred && printers.some((p) => p.code === preferred) ? preferred : printers[0]?.code;
    const [code, setCode] = useState(first ?? '');

    const preview = useQuery({
        queryKey: staffKeys.pcSticker(agentId, code),
        queryFn: () => devicesApi.getPcSticker(agentId, code),
        enabled: code !== '',
        retry: false,
    });

    // Invariant 29: the panel closes only once the machine took the sticker;
    // a refusal is said in the server's words and the panel stays open.
    const print = useMutation({
        networkMode: 'always',
        mutationFn: () => devicesApi.printPcSticker(agentId, code),
        onSuccess: (sent) => {
            toast.success(stickerSent(sent.text, sent.printer_label), 6000);
            onClose();
        },
        onError: (error) => toast.error(stationErrorText(error), 8000),
    });

    return (
        <div className="mt-3 flex min-w-0 flex-col gap-3 rounded-md border border-line p-3">
            <div className="flex flex-wrap items-end gap-2">
                <div className="w-72 max-w-full">
                    <Select
                        label="Принтер"
                        selectSize="sm"
                        value={code}
                        options={printers.map((p) => ({ value: p.code, label: p.label_uk }))}
                        onChange={(e) => setCode(e.target.value)}
                    />
                </div>
                <Button
                    variant="primary"
                    size="sm"
                    disabled={!preview.data}
                    isLoading={print.isPending}
                    onClick={() => print.mutate()}
                >
                    Надрукувати
                </Button>
                <Button variant="ghost" size="sm" onClick={onClose}>
                    Закрити
                </Button>
            </div>
            <div className="flex min-h-[96px] items-center justify-center rounded-lg border border-line bg-surface-raised p-3">
                {preview.data && (
                    <img
                        src={`data:image/png;base64,${preview.data.png}`}
                        alt={`Наклейка «${preview.data.text}»`}
                        className="h-auto max-h-[200px] w-auto max-w-full rounded"
                    />
                )}
                {preview.isError && (
                    <span className="text-center text-sm text-danger">
                        {stationErrorText(preview.error)}
                    </span>
                )}
                {preview.isLoading && <span className="text-sm text-ink-muted">оновлення…</span>}
            </div>
            {preview.data && (
                <span className="text-xs text-ink-muted">{APPROXIMATE_PREVIEW_NOTE}</span>
            )}
        </div>
    );
}
