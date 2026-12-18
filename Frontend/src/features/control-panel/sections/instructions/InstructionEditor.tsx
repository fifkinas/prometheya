import { useDeferredValue, useId, useState, type SyntheticEvent } from 'react';
import { Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    INSTRUCTION_KINDS,
    instructionsApi,
    SCOPE_MISSING,
    TITLE_BLANK,
    TITLE_MAX,
    type Instruction,
    type InstructionCreateBody,
    type InstructionKind,
} from '@/api/instructions.api';
import { instructionKeys } from '@/api/queryKeys';
import {
    Button,
    Input,
    Modal,
    Select,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
    type SelectOption,
} from '@/components/ui';
import { InstructionBody } from '@/features/instructions/InstructionBody';
import { batteryLabel, KIND_LABELS, postLabel } from '@/features/instructions/instructionLabels';

import { MediaStrip } from './MediaStrip';

interface EditorProps {
    /** The posts to file under, as `{ value: code, label }`. */
    postOptions: SelectOption[];
    /** The articles to file under, as `{ value: id, label }`. */
    batteryOptions: SelectOption[];
    onClose: () => void;
    /** A new instruction was saved: the editor reopens on it, so files can be added. */
    onCreated: (id: number) => void;
}

interface InstructionEditorProps extends EditorProps {
    /** The instruction to edit, or null for a new one. */
    instructionId: number | null;
}

/** The form's own copy of the fields: the two selects hold strings, '' meaning «none». */
interface FormValues {
    title: string;
    body_md: string;
    kind: InstructionKind;
    spec_code: string;
    battery_id: string;
    is_published: boolean;
}

const KIND_OPTIONS: SelectOption[] = INSTRUCTION_KINDS.map((kind) => ({
    value: kind,
    label: KIND_LABELS[kind],
}));

function initialValues(instruction: Instruction | null): FormValues {
    if (instruction === null) {
        return {
            title: '',
            body_md: '',
            kind: 'process',
            spec_code: '',
            battery_id: '',
            is_published: false,
        };
    }
    return {
        title: instruction.title,
        body_md: instruction.body_md,
        kind: instruction.kind,
        spec_code: instruction.spec_code ?? '',
        battery_id: instruction.battery_id === null ? '' : String(instruction.battery_id),
        is_published: instruction.is_published,
    };
}

/**
 * The options, plus the value the instruction already holds when the list
 * does not (a post retired from the dictionary, a card this reader cannot
 * list): a select that cannot show its own value shows the first option
 * instead, and a save would quietly move the instruction there.
 */
function withCurrent(options: SelectOption[], value: string, label: string): SelectOption[] {
    if (value === '' || options.some((option) => String(option.value) === value)) return options;
    return [...options, { value, label }];
}

function EditorForm({
    instruction,
    postOptions,
    batteryOptions,
    onClose,
    onCreated,
}: EditorProps & { instruction: Instruction | null }) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const formId = useId();
    const bodyId = useId();
    const [values, setValues] = useState<FormValues>(() => initialValues(instruction));
    const [formError, setFormError] = useState<string | null>(null);
    // The preview trails the typing by a frame when the text is long, rather
    // than the textarea trailing the fingers.
    const preview = useDeferredValue(values.body_md);

    const set = <K extends keyof FormValues>(key: K, value: FormValues[K]) =>
        setValues((current) => ({ ...current, [key]: value }));

    const save = useMutation({
        mutationFn: (body: InstructionCreateBody) =>
            instruction === null
                ? instructionsApi.create(body)
                : instructionsApi.update(instruction.id, body),
        onSuccess: (saved) => {
            // Seeded, so the editor that reopens on a new instruction draws it
            // at once instead of fetching what the server has just answered.
            queryClient.setQueryData(instructionKeys.one(saved.id), saved);
            void queryClient.invalidateQueries({ queryKey: instructionKeys.all });
            if (instruction === null) {
                toast.success(`Інструкцію «${saved.title}» створено`);
                onCreated(saved.id);
            } else {
                toast.success(`Інструкцію «${saved.title}» збережено`);
            }
        },
        // The server's sentence verbatim (an unknown post, a title too long):
        // it names the field and the repair.
        onError: (err: Error) => setFormError(err.message),
    });

    const remove = useMutation({
        mutationFn: (id: number) => instructionsApi.remove(id),
        onSuccess: () => {
            toast.success(`Інструкцію «${instruction?.title ?? ''}» видалено`);
            void queryClient.invalidateQueries({ queryKey: instructionKeys.all });
            onClose();
        },
        onError: (err: Error) => setFormError(err.message),
    });

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        const title = values.title.trim();
        // The server's two refusals, asked here first and in its own words:
        // an instruction addressed to nobody is unreachable from both tabs.
        if (title === '') {
            setFormError(TITLE_BLANK);
            return;
        }
        if (values.spec_code === '' && values.battery_id === '') {
            setFormError(SCOPE_MISSING);
            return;
        }
        setFormError(null);
        save.mutate({
            title,
            body_md: values.body_md,
            kind: values.kind,
            spec_code: values.spec_code || null,
            battery_id: values.battery_id ? Number(values.battery_id) : null,
            is_published: values.is_published,
        });
    };

    // Irreversible: the text and every file go with it (the CASCADE key).
    const askRemove = async () => {
        if (instruction === null) return;
        const confirmed = await confirm({
            title: 'Видалити інструкцію?',
            message: `«${instruction.title}» зникне разом з усіма фото, відео й 3D-моделями. Повернути її буде неможливо.`,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (confirmed) remove.mutate(instruction.id);
    };

    return (
        <div className="flex flex-col gap-5">
            <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
                <Input
                    label="Назва"
                    value={values.title}
                    maxLength={TITLE_MAX}
                    onChange={(e) => set('title', e.target.value)}
                />

                <div className="grid gap-4 sm:grid-cols-3">
                    <Select
                        label="Тип"
                        value={values.kind}
                        options={KIND_OPTIONS}
                        onChange={(e) =>
                            set(
                                'kind',
                                INSTRUCTION_KINDS.find((kind) => kind === e.target.value) ??
                                    'process',
                            )
                        }
                    />
                    <Select
                        label="Посада"
                        value={values.spec_code}
                        options={[
                            { value: '', label: 'Без посади' },
                            ...withCurrent(
                                postOptions,
                                values.spec_code,
                                // Only used when the options lack the value,
                                // which is then the instruction's own post.
                                postLabel(values.spec_code, instruction?.spec_label),
                            ),
                        ]}
                        onChange={(e) => set('spec_code', e.target.value)}
                    />
                    <Select
                        label="Виріб"
                        value={values.battery_id}
                        options={[
                            { value: '', label: 'Без виробу' },
                            ...withCurrent(
                                batteryOptions,
                                values.battery_id,
                                batteryLabel(Number(values.battery_id), instruction?.battery_name),
                            ),
                        ]}
                        onChange={(e) => set('battery_id', e.target.value)}
                    />
                </div>
                <p className="-mt-2 text-xs text-ink-muted">
                    Потрібна посада, виріб або обидва - за ними інструкцію й шукають.
                </p>

                <div className="grid gap-4 lg:grid-cols-2">
                    <div className="flex min-w-0 flex-col gap-2">
                        <label htmlFor={bodyId} className="text-sm font-semibold text-ink">
                            Текст
                        </label>
                        <textarea
                            id={bodyId}
                            value={values.body_md}
                            onChange={(e) => set('body_md', e.target.value)}
                            rows={14}
                            className="min-h-64 w-full resize-y rounded-lg border border-line bg-surface-raised/50 px-4 py-3 font-mono text-sm text-ink outline-none transition-colors focus:border-accent"
                        />
                        <p className="text-xs text-ink-muted">
                            Markdown: **жирний**, # заголовок, - список, таблиці.
                        </p>
                    </div>
                    <section
                        aria-label="Попередній перегляд"
                        className="flex min-w-0 flex-col gap-2"
                    >
                        <span className="text-sm font-semibold text-ink">Попередній перегляд</span>
                        <div className="min-h-64 min-w-0 overflow-y-auto rounded-lg border border-line bg-surface px-4 py-3">
                            {preview.trim() === '' ? (
                                <p className="text-sm text-ink-muted">
                                    Тут з&apos;явиться текст так, як його побачить працівник.
                                </p>
                            ) : (
                                <InstructionBody markdown={preview} surface="editor" />
                            )}
                        </div>
                    </section>
                </div>

                <Switch
                    checked={values.is_published}
                    onChange={(checked) => set('is_published', checked)}
                    label="Опубліковано"
                    description="Працівники бачать лише опубліковані інструкції."
                />
            </form>

            {instruction === null ? (
                <p className="text-sm text-ink-muted">
                    Фото, відео й 3D-моделі додаються після першого збереження.
                </p>
            ) : (
                <MediaStrip instructionId={instruction.id} media={instruction.media} />
            )}

            {formError !== null && (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {formError}
                </p>
            )}

            <div className="flex flex-col-reverse gap-3 border-t border-line pt-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                    {instruction !== null && (
                        <Button
                            type="button"
                            variant="danger"
                            isLoading={remove.isPending}
                            onClick={() => void askRemove()}
                        >
                            <Trash2 size={16} aria-hidden="true" />
                            Видалити інструкцію
                        </Button>
                    )}
                </div>
                <div className="flex gap-3">
                    <Button type="button" variant="secondary" onClick={onClose}>
                        Закрити
                    </Button>
                    <Button type="submit" form={formId} isLoading={save.isPending}>
                        Зберегти
                    </Button>
                </div>
            </div>
        </div>
    );
}

/** An instruction that exists: its body is fetched (the list carries none), then the form. */
function ExistingInstruction({ id, ...rest }: EditorProps & { id: number }) {
    const query = useQuery({
        queryKey: instructionKeys.one(id),
        queryFn: () => instructionsApi.get(id),
    });

    if (query.isPending) return <Skeleton lines={6} />;
    if (query.isError) {
        return (
            <div className="flex flex-col items-start gap-3">
                <p role="alert" className="text-sm font-semibold text-danger">
                    {query.error.message}
                </p>
                <Button type="button" variant="secondary" onClick={() => void query.refetch()}>
                    Спробувати ще раз
                </Button>
            </div>
        );
    }
    // Keyed by id: the form takes its values once, and a refetch after a save
    // (or an upload) must not throw away what is being typed.
    return <EditorForm key={query.data.id} instruction={query.data} {...rest} />;
}

/**
 * The editor: title, kind, post and/or article, the markdown with a live
 * preview, «Опубліковано», and — once the instruction exists — its files.
 */
export function InstructionEditor({ instructionId, ...rest }: InstructionEditorProps) {
    return (
        <Modal
            isOpen
            onClose={rest.onClose}
            title={instructionId === null ? 'Нова інструкція' : 'Редагувати інструкцію'}
            size="xl"
        >
            {instructionId === null ? (
                <EditorForm instruction={null} {...rest} />
            ) : (
                <ExistingInstruction id={instructionId} {...rest} />
            )}
        </Modal>
    );
}
