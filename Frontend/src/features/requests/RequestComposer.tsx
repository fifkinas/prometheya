import { useEffect, useId, useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ChevronLeft } from 'lucide-react';

import { authApi } from '@/api/authService';
import type { RequestReaders, WorkerRequest, WrittenKind } from '@/api/payments.schema';
import { Button } from '@/components/ui';

import {
    CONTEXT_LABELS,
    FILE_HINT,
    FILES_MAX,
    KIND_TITLES,
    MESSAGE_MAX,
    SEND_LABELS,
    WHY_NO_TEXT,
    bugContext,
    clock,
    contextValue,
    filesCount,
    megabytes,
    pickedKind,
    readersLine,
    refusalOf,
    type PickedKind,
} from './requestWords';

/** A file the person picked: its own refusal from the phone's side, if it has one. */
interface Picked {
    key: number;
    file: File;
    kind: PickedKind | null;
    refusal: string | null;
}

type Upload =
    | { state: 'waiting' }
    | { state: 'sending'; percent: number }
    | { state: 'done' }
    | { state: 'refused'; reason: string };

interface RequestComposerProps {
    /** The topics offered; one topic draws no choice at all. */
    topics: readonly WrittenKind[];
    initialKind: WrittenKind;
    /** D2a: who reads each kind, from the server. */
    readers: RequestReaders | undefined;
    onBack: () => void;
    backLabel: string;
    /** D10: the page the person was on before opening the form. */
    page: string;
    /** The request or a file landed — the lists refetch from the server. */
    onChanged: () => void;
}

/** «Фото 2» / «Відео» — the tile's name; the phone's own file name stays out of the way. */
function titleOf(picked: Picked, all: readonly Picked[]): string {
    if (picked.kind === 'video') return 'Відео';
    if (picked.kind === 'photo') {
        return `Фото ${all.filter((p) => p.kind === 'photo').indexOf(picked) + 1}`;
    }
    return 'Файл';
}

function uploadWords(upload: Upload | undefined): string {
    if (!upload || upload.state === 'waiting') return 'чекає черги';
    if (upload.state === 'sending') return `надсилається, ${upload.percent} %`;
    if (upload.state === 'done') return 'надіслано';
    return 'не надіслано';
}

/**
 * The form of «Звернення» («ЗК-2», P-180 D2, D6, amendment 1 D2a–D2c, D6a).
 *
 * The words go first, in one request, and the files follow one by one: the
 * text is never hostage to a file (D6). Each file then has its own line — sent,
 * sending with its percentage, waiting — and a refused one keeps the words and
 * the other files, says why in the server's sentence and offers another pick.
 * Nothing here says «надіслано» before the server has answered (invariant 29).
 */
export function RequestComposer({
    topics,
    initialKind,
    readers,
    onBack,
    backLabel,
    page,
    onChanged,
}: RequestComposerProps) {
    const fieldId = useId();
    const [kind, setKind] = useState<WrittenKind>(initialKind);
    const [text, setText] = useState('');
    const [picked, setPicked] = useState<Picked[]>([]);
    const [pickRefusal, setPickRefusal] = useState<string | null>(null);
    const [uploads, setUploads] = useState<Record<number, Upload>>({});
    const nextKey = useRef(1);
    const fileInput = useRef<HTMLInputElement>(null);
    const aborter = useRef<AbortController | null>(null);
    // The context is read once, when the form opens: it describes the moment
    // the person decided to write, not the moment they pressed the button.
    const [context] = useState(() => bugContext(page));

    useEffect(() => () => aborter.current?.abort(), []);

    const create = useMutation({
        mutationFn: () => {
            const ready = picked.filter((p) => p.refusal === null);
            return authApi.createRequest({
                kind,
                message: text.trim(),
                ...(kind === 'bug' && { context }),
                photos: ready.filter((p) => p.kind === 'photo').length,
                videos: ready.filter((p) => p.kind === 'video').length,
            });
        },
        onSuccess: (request) => {
            onChanged();
            void sendFiles(
                request,
                picked.filter((p) => p.refusal === null),
            );
        },
    });

    const sent: WorkerRequest | undefined = create.data;

    /** One file after another, each with its own fate; a refusal stops nothing else. */
    async function sendFiles(request: WorkerRequest, queue: readonly Picked[]) {
        if (queue.length === 0) return;
        aborter.current ??= new AbortController();
        const signal = aborter.current.signal;
        setUploads((now) => ({
            ...now,
            ...Object.fromEntries(queue.map((p) => [p.key, { state: 'waiting' }])),
        }));
        for (const item of queue) {
            if (signal.aborted) return;
            setUploads((now) => ({ ...now, [item.key]: { state: 'sending', percent: 0 } }));
            try {
                await authApi.uploadRequestFile(request.id, item.file, {
                    signal,
                    onProgress: ({ sent: done, total }) =>
                        setUploads((now) => ({
                            ...now,
                            [item.key]: {
                                state: 'sending',
                                percent:
                                    total > 0 ? Math.min(99, Math.round((done / total) * 100)) : 0,
                            },
                        })),
                });
                setUploads((now) => ({ ...now, [item.key]: { state: 'done' } }));
            } catch (error) {
                if (signal.aborted) return;
                setUploads((now) => ({
                    ...now,
                    [item.key]: {
                        state: 'refused',
                        reason: error instanceof Error ? error.message : 'Файл не надіслано.',
                    },
                }));
            }
        }
        onChanged();
    }

    const pick = (list: FileList | null) => {
        if (!list || list.length === 0) return;
        const room = FILES_MAX - picked.length;
        const chosen = Array.from(list).slice(0, Math.max(room, 0));
        const fresh = chosen.map((file) => ({
            key: nextKey.current++,
            file,
            kind: pickedKind(file),
            refusal: refusalOf(file),
        }));
        setPickRefusal(list.length > room ? 'До одного звернення можна додати до 5 файлів.' : null);
        if (sent) {
            // After sending: «Вибрати інший файл» — it goes straight to the request.
            setPicked((now) => [...now, ...fresh]);
            setUploads((now) => ({
                ...now,
                ...Object.fromEntries(
                    fresh
                        .filter((p) => p.refusal !== null)
                        .map((p) => [p.key, { state: 'refused', reason: p.refusal } as Upload]),
                ),
            }));
            void sendFiles(
                sent,
                fresh.filter((p) => p.refusal === null),
            );
            return;
        }
        const refused = fresh.find((p) => p.refusal !== null);
        if (refused) setPickRefusal(refused.refusal);
        setPicked((now) => [...now, ...fresh.filter((p) => p.refusal === null)]);
    };

    const openPicker = () => {
        if (fileInput.current) {
            fileInput.current.value = '';
            fileInput.current.click();
        }
    };

    const ready = text.trim().length > 0;
    const pickerInput = (
        <input
            ref={fileInput}
            type="file"
            accept="image/*,video/*"
            multiple={!sent}
            className="hidden"
            aria-hidden="true"
            tabIndex={-1}
            onChange={(e) => pick(e.target.files)}
        />
    );
    const back = (
        <Button variant="ghost" size="sm" className="self-start" onClick={onBack}>
            <ChevronLeft size={16} aria-hidden="true" />
            {backLabel}
        </Button>
    );

    if (sent) {
        const states = picked.map((p) => uploads[p.key]);
        const pending = states.some((u) => !u || u.state === 'waiting' || u.state === 'sending');
        const done = picked.filter((p) => uploads[p.key]?.state === 'done');
        const refused = picked.filter((p) => uploads[p.key]?.state === 'refused');
        const doneCount = filesCount(
            done.filter((p) => p.kind === 'photo').length,
            done.filter((p) => p.kind === 'video').length,
        );
        // D6a: while files travel, the hour the words left; after, what stands.
        const standing =
            pending || !doneCount
                ? `Текст надіслано о ${clock(sent.created_at)}.`
                : refused.length > 0
                  ? `Текст і ${doneCount} вже надіслано.`
                  : `Текст і ${doneCount} надіслано.`;
        const room = picked.length - refused.length < FILES_MAX;
        return (
            <div className="flex flex-col gap-4">
                {back}
                <h3 className="m-0 text-base font-semibold text-ink">{KIND_TITLES[sent.kind]}</h3>
                <p className="m-0 text-sm break-words whitespace-pre-line text-ink-muted">
                    «{sent.message}»
                </p>
                <p className="m-0 text-sm font-semibold text-ink" role="status">
                    {standing}
                </p>
                {picked.length > 0 && (
                    <ul className="m-0 flex list-none flex-col gap-2 p-0">
                        {picked.map((p) => {
                            const upload = uploads[p.key];
                            return (
                                <li
                                    key={p.key}
                                    className={`flex flex-col gap-1 rounded-md border p-3 ${
                                        upload?.state === 'refused'
                                            ? 'border-danger/40'
                                            : 'border-line'
                                    }`}
                                >
                                    <span className="text-sm font-semibold text-ink">
                                        {titleOf(p, picked)} — {uploadWords(upload)}
                                    </span>
                                    <span className="text-xs text-ink-muted tnum">
                                        {megabytes(p.file.size)}
                                    </span>
                                    {upload?.state === 'sending' && (
                                        <div
                                            className="h-1.5 w-full overflow-hidden rounded-full bg-surface-raised"
                                            role="progressbar"
                                            aria-label={`${titleOf(p, picked)}: надіслано відсотків`}
                                            aria-valuenow={upload.percent}
                                            aria-valuemin={0}
                                            aria-valuemax={100}
                                        >
                                            <div
                                                className="h-full bg-accent"
                                                style={{ width: `${upload.percent}%` }}
                                            />
                                        </div>
                                    )}
                                </li>
                            );
                        })}
                    </ul>
                )}
                {!pending && refused.length > 0 && (
                    <div
                        role="alert"
                        className="flex flex-col gap-3 rounded-md border border-danger/30 p-3"
                    >
                        {refused.map((p) => {
                            const upload = uploads[p.key];
                            return (
                                <p key={p.key} className="m-0 text-sm text-danger">
                                    {upload?.state === 'refused' ? upload.reason : ''}
                                </p>
                            );
                        })}
                        {room && (
                            <Button variant="secondary" className="self-start" onClick={openPicker}>
                                Вибрати інший файл
                            </Button>
                        )}
                        {pickRefusal && <p className="m-0 text-sm text-danger">{pickRefusal}</p>}
                    </div>
                )}
                {pickerInput}
            </div>
        );
    }

    const photos = picked.filter((p) => p.kind === 'photo');
    return (
        <div className="flex flex-col gap-4">
            {back}
            <h3 className="m-0 text-base font-semibold text-ink">Нове звернення</h3>

            <div className="flex flex-col gap-2">
                {topics.length > 1 ? (
                    <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                        <legend className="mb-2 text-sm font-semibold text-ink">Про що</legend>
                        <div className="flex flex-wrap gap-2">
                            {topics.map((topic) => (
                                <label
                                    key={topic}
                                    className={`flex min-h-[44px] cursor-pointer items-center gap-2 rounded-md border px-3 text-sm ${
                                        topic === kind
                                            ? 'border-accent font-semibold text-ink'
                                            : 'border-line text-ink-muted'
                                    }`}
                                >
                                    <input
                                        type="radio"
                                        name={`${fieldId}-topic`}
                                        value={topic}
                                        checked={topic === kind}
                                        onChange={() => setKind(topic)}
                                    />
                                    {KIND_TITLES[topic]}
                                </label>
                            ))}
                        </div>
                    </fieldset>
                ) : (
                    <p className="m-0 text-sm font-semibold text-ink">{KIND_TITLES[kind]}</p>
                )}
                <p className="m-0 text-sm text-ink-muted">{readersLine(readers?.[kind])}</p>
            </div>

            <div className="flex flex-col gap-1">
                <label htmlFor={`${fieldId}-text`} className="text-sm font-semibold text-ink">
                    {kind === 'bug' ? 'Що сталося' : 'Текст звернення'}
                </label>
                {kind === 'bug' && (
                    <span className="text-xs text-ink-subtle">
                        Що ви робили, що побачили і що мало бути.
                    </span>
                )}
                <textarea
                    id={`${fieldId}-text`}
                    className="min-h-[120px] w-full resize-y rounded-md border border-line bg-surface p-3 text-base text-ink outline-none focus:border-accent"
                    maxLength={MESSAGE_MAX}
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                />
                <span className="self-end text-xs text-ink-subtle tnum">
                    {text.length} / {MESSAGE_MAX}
                </span>
            </div>

            <div className="flex flex-col gap-2">
                {picked.length > 0 && (
                    <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
                        {picked.map((p) => (
                            <li
                                key={p.key}
                                className="flex w-full max-w-[132px] flex-col gap-2 rounded-md border border-line p-2"
                            >
                                <span className="truncate text-sm font-semibold text-ink">
                                    {p.kind === 'photo'
                                        ? `Фото ${photos.indexOf(p) + 1}`
                                        : titleOf(p, picked)}
                                </span>
                                <span className="text-xs text-ink-muted tnum">
                                    {megabytes(p.file.size)}
                                </span>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label={`Прибрати ${titleOf(p, picked)}`}
                                    onClick={() =>
                                        setPicked((now) => now.filter((x) => x.key !== p.key))
                                    }
                                >
                                    Прибрати
                                </Button>
                            </li>
                        ))}
                    </ul>
                )}
                {picked.length < FILES_MAX && (
                    <Button variant="secondary" className="self-start" onClick={openPicker}>
                        Додати фото або відео
                    </Button>
                )}
                <span className="text-xs text-ink-subtle">{FILE_HINT}</span>
                {pickRefusal && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {pickRefusal}
                    </p>
                )}
                {pickerInput}
            </div>

            {kind === 'bug' && (
                <details className="rounded-md border border-line p-3">
                    <summary className="cursor-pointer text-sm font-semibold text-ink">
                        Разом із повідомленням піде
                    </summary>
                    <dl className="m-0 mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                        {Object.entries(context).map(([key, value]) => (
                            <div key={key} className="contents">
                                <dt className="text-ink-muted">{CONTEXT_LABELS[key] ?? key}:</dt>
                                <dd className="m-0 break-words text-ink">{contextValue(value)}</dd>
                            </div>
                        ))}
                    </dl>
                </details>
            )}

            <div className="flex flex-col gap-2">
                <Button
                    variant="primary"
                    size="lg"
                    disabled={!ready}
                    isLoading={create.isPending}
                    onClick={() => create.mutate()}
                >
                    {SEND_LABELS[kind]}
                </Button>
                {!ready && <p className="m-0 text-sm text-ink-muted">{WHY_NO_TEXT}</p>}
                {create.isError && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {create.error.message}
                    </p>
                )}
            </div>
        </div>
    );
}
