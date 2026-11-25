import { useId, useRef, useState } from 'react';

import { ORDER_FILE_MAX_BYTES, type OrderFileKind } from '@/api/orders.api';
import { Button, Select } from '@/components/ui';

import { FILE_KIND_WORDS, fileSize } from '../words';

/** The server's own cap, so the eleventh file is refused before it is sent. */
const FILES_MAX = 10;

export interface PendingFile {
    file: File;
    kind: OrderFileKind;
}

/**
 * «Файли» of a new order — the block of the form before «У-9a», moved as it
 * was (only its label raised to the form's 12 px floor) (wave 2 reworks it: a kind per file and a drop target, P-167 D6). The
 * files are attached right after the placement; one that fails then is named
 * on the order page, where «Прикріпити файл» repairs it.
 */
export default function OrderFiles({
    files,
    onFiles,
}: {
    files: PendingFile[];
    onFiles: (files: PendingFile[]) => void;
}) {
    const inputId = useId();
    const kindId = useId();
    const fileInput = useRef<HTMLInputElement>(null);
    const [fileKind, setFileKind] = useState<OrderFileKind>('invoice');
    const [fileError, setFileError] = useState<string | null>(null);

    const addFiles = (picked: FileList | null) => {
        setFileError(null);
        const next = [...files];
        for (const file of Array.from(picked ?? [])) {
            if (next.length >= FILES_MAX) {
                setFileError(`До замовлення можна прикріпити до ${FILES_MAX} файлів.`);
                break;
            }
            if (file.size > ORDER_FILE_MAX_BYTES) {
                setFileError(`${file.name}: файл до 5 МБ — зменште його або зробіть PDF.`);
                continue;
            }
            next.push({ file, kind: fileKind });
        }
        onFiles(next);
        if (fileInput.current) fileInput.current.value = '';
    };

    return (
        <section aria-label="Файли" className="flex flex-col gap-3">
            <h3 className="m-0 text-base font-semibold text-ink">Файли</h3>
            <p className="m-0 text-sm text-ink-muted">
                Накладна чи інший документ: PDF, зображення, Excel або Word, до 5 МБ кожен, до{' '}
                {FILES_MAX} на замовлення. Прикріпляться одразу після розміщення.
            </p>
            {files.length > 0 && (
                <ul className="m-0 list-none divide-y divide-line rounded-lg border border-line p-0">
                    {files.map((pending, index) => (
                        <li
                            key={`${pending.file.name}-${index}`}
                            className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
                        >
                            <span className="text-sm text-ink-muted">
                                {FILE_KIND_WORDS[pending.kind]}
                            </span>
                            <span className="min-w-0 flex-1 truncate text-sm text-ink">
                                {pending.file.name}
                            </span>
                            <span className="text-[13px] text-ink-subtle sm:text-xs">
                                {fileSize(pending.file.size)}
                            </span>
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                onClick={() => onFiles(files.filter((_, i) => i !== index))}
                                aria-label={`Прибрати файл ${pending.file.name}`}
                            >
                                Прибрати
                            </Button>
                        </li>
                    ))}
                </ul>
            )}
            <div className="flex flex-wrap items-end gap-3">
                <div className="flex w-56 flex-col gap-2">
                    {/* The label at the form's 12 px floor, not the primitive's 11 px overline. */}
                    <label htmlFor={kindId} className="pl-2 overline text-[13px]! sm:text-xs!">
                        Що це за файл
                    </label>
                    <Select
                        id={kindId}
                        selectSize="sm"
                        value={fileKind}
                        onChange={(e) => setFileKind(e.target.value as OrderFileKind)}
                        options={[
                            { value: 'invoice', label: 'Накладна' },
                            { value: 'other', label: 'Інший документ' },
                        ]}
                    />
                </div>
                <input
                    ref={fileInput}
                    id={inputId}
                    type="file"
                    aria-label="Файл до замовлення"
                    multiple
                    className="sr-only"
                    accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"
                    onChange={(e) => addFiles(e.target.files)}
                />
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => fileInput.current?.click()}
                >
                    Вибрати файл
                </Button>
            </div>
            {fileError && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {fileError}
                </p>
            )}
        </section>
    );
}
