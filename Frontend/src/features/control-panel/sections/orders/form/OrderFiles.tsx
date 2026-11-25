import { useId, useRef, useState } from 'react';

import { ORDER_FILE_MAX_BYTES, type OrderFileKind } from '@/api/orders.api';
import { Button, Select } from '@/components/ui';

import { fileSize } from '../words';

/** The server's own cap, so the eleventh file is refused before it is sent. */
const FILES_MAX = 10;

export interface PendingFile {
    file: File;
    kind: OrderFileKind;
}

const KIND_OPTIONS = [
    { value: 'invoice', label: 'Накладна' },
    { value: 'other', label: 'Інший документ' },
];

/** A PDF or a picture — what an invoice arrives as. */
const looksLikeInvoice = (file: File): boolean =>
    file.type === 'application/pdf' ||
    file.type.startsWith('image/') ||
    /\.(pdf|png|jpe?g)$/i.test(file.name);

/**
 * «Файли» of a new order («У-9a» wave 2, P-167 D6): one area — drop the files
 * here or «Вибрати файли» (a real file input under the button; the drop
 * target is a convenience, the button always works). Every chosen file is a
 * row with ITS OWN kind: the first PDF or picture is «Накладна» unless one
 * already is, the rest «Інший документ» — the kind is chosen after the file,
 * where it can be seen what the file is.
 *
 * The files are attached right after the placement; one that fails then is
 * named on the order page, where «Прикріпити файл» repairs it.
 */
export default function OrderFiles({
    files,
    onFiles,
}: {
    files: PendingFile[];
    onFiles: (files: PendingFile[]) => void;
}) {
    const inputId = useId();
    const fileInput = useRef<HTMLInputElement>(null);
    const [fileError, setFileError] = useState<string | null>(null);
    const [over, setOver] = useState(false);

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
            const invoiceTaken = next.some((pending) => pending.kind === 'invoice');
            next.push({
                file,
                kind: !invoiceTaken && looksLikeInvoice(file) ? 'invoice' : 'other',
            });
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
                            key={`${pending.file.name}-${String(index)}`}
                            className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2"
                        >
                            {/* On a phone the name wraps anywhere and the row grows;
                                at 640 px and up it is one line with «…». */}
                            <span className="min-w-0 flex-1 basis-40 text-sm text-ink [overflow-wrap:anywhere] sm:truncate">
                                {pending.file.name}
                            </span>
                            <span className="text-[13px] text-ink-subtle tabular-nums sm:text-xs">
                                {fileSize(pending.file.size)}
                            </span>
                            <div className="w-44">
                                <Select
                                    selectSize="sm"
                                    aria-label={`Що це за файл: ${pending.file.name}`}
                                    value={pending.kind}
                                    onChange={(e) =>
                                        onFiles(
                                            files.map((row, i) =>
                                                i === index
                                                    ? {
                                                          ...row,
                                                          kind: e.target.value as OrderFileKind,
                                                      }
                                                    : row,
                                            ),
                                        )
                                    }
                                    options={KIND_OPTIONS}
                                />
                            </div>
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
            <div
                onDragOver={(e) => {
                    e.preventDefault();
                    setOver(true);
                }}
                onDragLeave={() => setOver(false)}
                onDrop={(e) => {
                    e.preventDefault();
                    setOver(false);
                    addFiles(e.dataTransfer.files);
                }}
                className={`flex flex-wrap items-center gap-3 rounded-lg border border-dashed px-4 py-4 transition-colors ${
                    over ? 'border-accent bg-accent/10' : 'border-line'
                }`}
            >
                <span className="text-sm text-ink-muted">Перетягніть файли сюди або</span>
                <input
                    ref={fileInput}
                    id={inputId}
                    type="file"
                    aria-label="Файли до замовлення"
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
                    Вибрати файли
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
