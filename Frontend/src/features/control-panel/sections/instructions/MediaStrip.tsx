import { useRef, useState, type ChangeEvent } from 'react';
import { Upload } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    formatMediaSize,
    instructionsApi,
    instructionThumbUrl,
    MAX_MEDIA_BYTES,
    MEDIA_ACCEPT,
    MEDIA_TOO_LARGE,
    type InstructionMedia,
} from '@/api/instructions.api';
import { instructionKeys } from '@/api/queryKeys';
import { Button, useConfirm, useToast } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import { MEDIA_KIND_LABELS } from '@/features/instructions/instructionLabels';
import { MediaViewer } from '@/features/instructions/MediaViewer';

interface MediaStripProps {
    instructionId: number;
    /** The files as the open instruction lists them, in their order. */
    media: readonly InstructionMedia[];
}

/**
 * The files hung on one instruction: add, look, delete.
 *
 * An upload goes straight to the server and is on the instruction the moment
 * it is accepted — there is nothing to «Зберегти» afterwards. A file over the
 * server's 50 MB is refused HERE, before a byte leaves the browser, with the
 * server's own sentence and the file's size beside it: a director on factory
 * Wi-Fi learns in a second what the server would have told him after a
 * minute of uploading. What the server can still refuse (a codec a phone
 * cannot play, a model it cannot read) comes back as its sentence, verbatim.
 */
export function MediaStrip({ instructionId, media }: MediaStripProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const inputRef = useRef<HTMLInputElement>(null);
    const [error, setError] = useState<string | null>(null);
    const [selectedId, setSelectedId] = useState<number | null>(null);
    const selected = media.find((item) => item.id === selectedId) ?? null;

    // The strip's own list and every list the file shows up in.
    const refresh = () => queryClient.invalidateQueries({ queryKey: instructionKeys.all });

    const upload = useMutation({
        mutationFn: (file: File) => instructionsApi.uploadMedia(instructionId, file),
        onSuccess: (added) => {
            toast.success(`Вкладення «${added.filename}» додано`);
            void refresh();
        },
        onError: (err: Error) => setError(err.message),
    });

    const remove = useMutation({
        mutationFn: (item: InstructionMedia) => instructionsApi.deleteMedia(item.id),
        onSuccess: (_res, item) => {
            toast.success(`Вкладення «${item.filename}» видалено`);
            if (selectedId === item.id) setSelectedId(null);
            void refresh();
        },
        onError: (err: Error) => setError(err.message),
    });

    const pick = (event: ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0];
        // Emptied, so the same file can be chosen again after a refusal —
        // the browser fires no change for a value that did not change.
        event.target.value = '';
        if (!file) return;
        if (file.size > MAX_MEDIA_BYTES) {
            setError(`${MEDIA_TOO_LARGE} Цей файл - ${formatMediaSize(file.size)}.`);
            return;
        }
        setError(null);
        upload.mutate(file);
    };

    // Deleting a file cannot be undone — the bytes live only in the database.
    const askRemove = async (item: InstructionMedia) => {
        const confirmed = await confirm({
            title: 'Видалити вкладення?',
            message: `«${item.filename}» буде видалено з інструкції назавжди.`,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (confirmed) remove.mutate(item);
    };

    return (
        <section aria-label="Вкладення" className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                    <h4 className="text-sm font-semibold text-ink">Вкладення</h4>
                    <p className="text-xs text-ink-muted">
                        Фото, відео або 3D-модель, до 50 МБ на файл.
                    </p>
                </div>
                <input
                    ref={inputRef}
                    type="file"
                    accept={MEDIA_ACCEPT}
                    aria-label="Файл вкладення"
                    className="hidden"
                    onChange={pick}
                />
                <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    isLoading={upload.isPending}
                    onClick={() => inputRef.current?.click()}
                >
                    <Upload size={16} aria-hidden="true" />
                    Додати файл
                </Button>
            </div>

            {upload.isPending && (
                <p role="status" className="text-sm text-ink-muted">
                    {`Надсилається «${upload.variables.name}» (${formatMediaSize(upload.variables.size)}).`}
                </p>
            )}

            {error !== null && (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {error}
                </p>
            )}

            {media.length === 0 ? (
                <p className="text-sm text-ink-muted">Вкладень ще немає.</p>
            ) : (
                <ul className="flex flex-wrap gap-3">
                    {media.map((item) => (
                        <li key={item.id} className="flex w-40 flex-col gap-1.5">
                            <button
                                type="button"
                                onClick={() =>
                                    setSelectedId((open) => (open === item.id ? null : item.id))
                                }
                                aria-pressed={selectedId === item.id}
                                aria-label={`Переглянути: ${item.filename}`}
                                className="w-fit rounded-md"
                            >
                                <CatalogThumb
                                    src={instructionThumbUrl(item)}
                                    label={item.filename}
                                    size="lg"
                                />
                            </button>
                            <p className="truncate text-xs text-ink-muted" title={item.filename}>
                                <span className="font-semibold text-ink">
                                    {MEDIA_KIND_LABELS[item.kind]}
                                </span>
                                {' · '}
                                <span className="tabular-nums">{formatMediaSize(item.bytes)}</span>
                            </p>
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={remove.isPending}
                                onClick={() => void askRemove(item)}
                                aria-label={`Видалити вкладення: ${item.filename}`}
                            >
                                Видалити
                            </Button>
                        </li>
                    ))}
                </ul>
            )}

            {selected !== null && (
                <div className="rounded-lg border border-line p-3">
                    <MediaViewer media={selected} />
                </div>
            )}
        </section>
    );
}
