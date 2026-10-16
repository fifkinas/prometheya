import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive } from 'lucide-react';

import { ApiError } from '@/api/client';
import {
    directorApi,
    type RetentionChange,
    type RetentionKind,
    type RetentionTally,
    type RetentionWindows,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { ContractMismatchError } from '@/api/validate';
import {
    Button,
    Card,
    CardHeader,
    Input,
    Select,
    Skeleton,
    useConfirm,
    useToast,
} from '@/components/ui';
import { useIdleValue } from '@/hooks/useIdleValue';
import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * «Зберігання даних» — how long the plant keeps each kind of record («Ш-5»,
 * owner 16.10.2026: a finer setting per kind, «назавжди» a value a person can
 * pick, the card for «Керівник зміни», «Директор» and «Програміст» only).
 *
 * The card draws what the server sends. The kinds — their labels, bounds,
 * defaults and the count of what tonight's pass would remove — are the
 * registry in `services/retention_windows.py`; nothing here names a kind, so a
 * kind added or retired on the server needs no change in this file. A group
 * the card does not know lands under «Інше».
 *
 * Shortening a window is the one irreversible thing here: the draft fetches
 * how many records the new window reaches now, and «Зберегти вікна» asks
 * before it saves one that reaches any. Widening a window or choosing
 * «Назавжди» deletes nothing and saves without a question.
 *
 * The payload is parsed strictly (`validateStrict`): on 16.10.2026 a card of
 * the previous version read a field the new server no longer sent and took the
 * whole panel down. An answer of another shape is this card's own error state.
 */

const FOREVER = 'forever';
const OTHER = 'other';

// The presets the «Зберігати» list offers, shown only inside a kind's bounds.
const PRESETS: readonly { days: number; label: string }[] = [
    { days: 30, label: '30 днів' },
    { days: 60, label: '60 днів' },
    { days: 90, label: '90 днів' },
    { days: 180, label: '180 днів' },
    { days: 365, label: '1 рік' },
    { days: 1095, label: '3 роки' },
];

// The two groups the server sorts its kinds into, and the sentence each opens with.
const GROUPS: readonly { code: string; title: string; note: string }[] = [
    {
        code: 'business',
        title: 'Ділові записи',
        note: 'Ділові записи зберігаються назавжди за правилом власника 16.10.2026, поки хтось тут не вибере вікно; кожна зміна записується в журнал дій.',
    },
    {
        code: 'technical',
        title: 'Технічні записи',
        note: 'Технічні записи — сеанси й пристрої; вікно за замовчуванням 30 днів, «Назавжди» можна вибрати й тут.',
    },
];
const OTHER_GROUP = 'Інше';

const VERSION_SENTENCE = 'Картка отримала відповідь іншої версії сайту — перезавантажте сторінку';

/** What the person has picked for one kind and not saved yet. */
interface Draft {
    choice: string;
    typed: string;
}

const choiceOf = (kind: RetentionKind): Draft => {
    if (kind.days === null) return { choice: FOREVER, typed: '' };
    if (PRESETS.some((p) => p.days === kind.days)) return { choice: String(kind.days), typed: '' };
    return { choice: OTHER, typed: String(kind.days) };
};

/** The days a draft stands for: null is «назавжди», NaN is not a number yet. */
const daysOf = (draft: Draft): number | null => {
    if (draft.choice === FOREVER) return null;
    if (draft.choice === OTHER) {
        return /^\d{1,4}$/.test(draft.typed.trim()) ? Number(draft.typed.trim()) : Number.NaN;
    }
    return Number(draft.choice);
};

const outOfBounds = (kind: RetentionKind, days: number | null): string | undefined =>
    days !== null && !(days >= kind.floor && days <= kind.ceiling)
        ? `„${kind.label}“ — від ${kind.floor} до ${kind.ceiling} днів або назавжди`
        : undefined;

/** Does `next` delete something `kind.days` kept? */
const shortens = (kind: RetentionKind, next: number | null): boolean =>
    next !== null && !Number.isNaN(next) && (kind.days === null || next < kind.days);

const daysWords = (days: number | null): string =>
    days === null ? 'назавжди' : `${days} ${plural(days, 'день', 'дні', 'днів')}`;

const counted = (rows: number, unit: readonly [string, string, string]): string =>
    `${rows} ${plural(rows, unit[0], unit[1], unit[2])}`;

const KYIV_STAMP = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
});

/** «19.10.2026 09:12» in Kyiv time, whatever the device's own zone. */
const stamp = (iso: string): string => {
    const parts = Object.fromEntries(
        KYIV_STAMP.formatToParts(new Date(iso)).map((part) => [part.type, part.value]),
    );
    return `${parts.day}.${parts.month}.${parts.year} ${parts.hour}:${parts.minute}`;
};

const stateLine = (kind: RetentionKind): string => {
    const now = `Зараз: ${daysWords(kind.days)}`;
    if (!kind.changed_at) return `${now} — ніхто не змінював`;
    if (!kind.changed_by) return `${now} — з міграції ${stamp(kind.changed_at)}`;
    return `${now} — встановив ${kind.changed_by} ${stamp(kind.changed_at)}`;
};

const tonightLine = (kind: RetentionKind, nightAt: string): string | null => {
    if (kind.days === null || !kind.tonight) return null;
    if (kind.tonight.rows === 0) return 'Цієї ночі нічого: старших за вікно записів немає';
    return `Цієї ночі о ${nightAt} буде видалено: ${counted(kind.tonight.rows, kind.unit)} до ${formatFullDate(kind.tonight.until)}`;
};

const previewLine = (kind: RetentionKind, tally: RetentionTally): string =>
    tally.rows === 0 || !tally.oldest
        ? 'Записів поки немає'
        : `Під це вікно зараз потрапляє ${counted(tally.rows, kind.unit)} з ${formatFullDate(tally.oldest)} по ${formatFullDate(tally.until)}`;

interface KindRowProps {
    kind: RetentionKind;
    draft: Draft;
    nightAt: string;
    onDraft: (draft: Draft) => void;
}

function KindRow({ kind, draft, nightAt, onDraft }: KindRowProps) {
    const days = daysOf(draft);
    // An empty field is a number not typed yet: the hint says the range, and
    // the refusal waits for something to refuse.
    const refusal =
        draft.choice === OTHER && draft.typed.trim() !== '' ? outOfBounds(kind, days) : undefined;
    const invalid = Number.isNaN(days) || refusal !== undefined;
    // The preview follows the draft once it stops changing, and only for a
    // window that would delete what is kept today.
    const settled = useIdleValue(invalid || !shortens(kind, days) ? null : days, 400);
    const preview = useQuery({
        queryKey: directorKeys.retentionPreview(kind.code, settled ?? 0),
        queryFn: () => directorApi.previewRetentionWindow(kind.code, settled ?? 0),
        enabled: settled !== null && settled === days,
    });

    const options = [
        { value: FOREVER, label: 'Назавжди' },
        ...PRESETS.filter((p) => p.days >= kind.floor && p.days <= kind.ceiling).map((p) => ({
            value: String(p.days),
            label: p.label,
        })),
        { value: OTHER, label: 'Інший строк…' },
    ];
    const tonight = tonightLine(kind, nightAt);

    return (
        <div
            role="group"
            aria-label={kind.label}
            className="flex flex-col gap-2 border-t border-line pt-4 first:border-t-0 first:pt-0"
        >
            <div>
                <p className="font-medium text-ink">{kind.label}</p>
                <p className="text-sm text-ink-muted">{kind.explain}</p>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <Select
                    selectSize="sm"
                    label="Зберігати"
                    options={options}
                    value={draft.choice}
                    onChange={(event) => {
                        const choice = event.target.value;
                        // «Інший строк» starts from the window in force, so
                        // the field opens on a number rather than on a refusal.
                        const typed =
                            choice === OTHER && draft.typed === '' && kind.days !== null
                                ? String(kind.days)
                                : draft.typed;
                        onDraft({ choice, typed });
                    }}
                />
                {draft.choice === OTHER && (
                    <Input
                        type="number"
                        inputSize="sm"
                        label="Строк, днів"
                        hint={`від ${kind.floor} до ${kind.ceiling}`}
                        error={refusal}
                        min={kind.floor}
                        max={kind.ceiling}
                        value={draft.typed}
                        onChange={(event) => onDraft({ ...draft, typed: event.target.value })}
                    />
                )}
            </div>
            <p className="text-sm text-ink-muted">{stateLine(kind)}</p>
            {tonight && <p className="text-sm text-ink">{tonight}</p>}
            {settled !== null && settled === days && preview.data && (
                <p className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-ink">
                    {previewLine(kind, preview.data)}
                </p>
            )}
        </div>
    );
}

const isForeignVersion = (error: unknown): boolean =>
    error instanceof ContractMismatchError || (error instanceof ApiError && error.status === 404);

export default function RetentionPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const { data, isLoading, error } = useQuery({
        queryKey: directorKeys.retentionWindows(),
        queryFn: directorApi.getRetentionWindows,
    });

    // Only the kinds somebody touched. What is on screen for the rest is the
    // server's answer, and after a save every kind goes back to being one.
    const [drafts, setDrafts] = useState<Record<string, Draft>>({});
    const [asking, setAsking] = useState(false);

    const save = useMutation({
        mutationFn: (changes: RetentionChange[]) => directorApi.saveRetentionWindows(changes),
        onSuccess: (answer: RetentionWindows) => {
            setDrafts({});
            queryClient.setQueryData(directorKeys.retentionWindows(), answer);
            toast.success(
                answer.changed ? 'Вікна зберігання збережено' : 'Вікна зберігання не змінилися',
            );
        },
        onError: (failure: Error) =>
            toast.error(failure.message || 'Не вдалося зберегти вікна зберігання', 6000),
    });

    const kinds = data?.kinds ?? [];
    const draftOf = (kind: RetentionKind): Draft => drafts[kind.code] ?? choiceOf(kind);
    // The kinds whose draft differs from the server's window, with the days drafted.
    const moved = kinds.flatMap((kind) => {
        const draft = drafts[kind.code];
        if (!draft) return [];
        const days = daysOf(draft);
        return days === kind.days ? [] : [{ kind, days }];
    });
    const invalid = moved.some(
        ({ kind, days }) => Number.isNaN(days) || outOfBounds(kind, days) !== undefined,
    );

    const submit = async () => {
        if (!data) return;
        const changes = moved.map(({ kind, days }) => ({ kind: kind.code, days }));
        const shortened = moved.flatMap(({ kind, days }) =>
            days !== null && shortens(kind, days) ? [{ kind, days }] : [],
        );
        setAsking(true);
        try {
            const reached = await Promise.all(
                shortened.map(async ({ kind, days }) => {
                    const tally = await queryClient.fetchQuery({
                        queryKey: directorKeys.retentionPreview(kind.code, days),
                        queryFn: () => directorApi.previewRetentionWindow(kind.code, days),
                    });
                    return { kind, tally };
                }),
            );
            const hits = reached.filter(({ tally }) => tally.rows > 0);
            if (hits.length > 0) {
                const line = ({ kind, tally }: (typeof hits)[number]) =>
                    `${counted(tally.rows, kind.unit_acc)} «${kind.label}» до ${formatFullDate(tally.until)}`;
                const single = hits.length === 1 ? hits[0] : undefined;
                const ok = await confirm({
                    title: single
                        ? `Видалити назавжди ${line(single)} — цієї ночі о ${data.night_at}?`
                        : `Видалити назавжди записи цієї ночі о ${data.night_at}?`,
                    message: single ? (
                        'Повернути їх зможе лише відновлення з копії.'
                    ) : (
                        <>
                            <ul className="mb-2 list-disc pl-5">
                                {hits.map((hit) => (
                                    <li key={hit.kind.code}>{line(hit)}</li>
                                ))}
                            </ul>
                            Повернути їх зможе лише відновлення з копії.
                        </>
                    ),
                    confirmLabel: 'Встановити вікно і видаляти',
                    danger: true,
                });
                if (!ok) return;
            }
            save.mutate(changes);
        } catch (failure) {
            toast.error(
                failure instanceof Error && failure.message
                    ? failure.message
                    : 'Не вдалося порахувати записи під нове вікно — спробуйте ще раз',
                6000,
            );
        } finally {
            setAsking(false);
        }
    };

    const groups = [
        ...GROUPS.map((group) => ({
            ...group,
            kinds: kinds.filter((kind) => kind.group === group.code),
        })),
        {
            code: '',
            title: OTHER_GROUP,
            note: '',
            kinds: kinds.filter((kind) => !GROUPS.some((group) => group.code === kind.group)),
        },
    ].filter((group) => group.kinds.length > 0);

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Archive size={16} aria-hidden="true" />
                        Зберігання даних
                    </span>
                }
                subtitle="Скільки сайт зберігає кожен вид записів і що видаляє нічне очищення"
                action={
                    data ? (
                        <Button
                            variant="success"
                            size="sm"
                            disabled={moved.length === 0 || invalid || asking}
                            isLoading={save.isPending || asking}
                            onClick={() => void submit()}
                        >
                            Зберегти вікна
                        </Button>
                    ) : undefined
                }
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !data && error && (
                <div
                    role="alert"
                    className="flex flex-col items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink"
                >
                    <p>
                        {isForeignVersion(error)
                            ? VERSION_SENTENCE
                            : 'Не вдалося прочитати вікна зберігання: сервер не відповів. Оновіть сторінку.'}
                    </p>
                    {isForeignVersion(error) && (
                        <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => window.location.reload()}
                        >
                            Перезавантажити сторінку
                        </Button>
                    )}
                </div>
            )}

            {data && (
                <div className="flex flex-col gap-6">
                    {groups.map((group) => (
                        <section key={group.title} className="flex flex-col gap-4">
                            <div>
                                <h3 className="text-sm font-semibold text-ink">{group.title}</h3>
                                {group.note && (
                                    <p className="text-sm text-ink-muted">{group.note}</p>
                                )}
                            </div>
                            {group.kinds.map((kind) => (
                                <KindRow
                                    key={kind.code}
                                    kind={kind}
                                    draft={draftOf(kind)}
                                    nightAt={data.night_at}
                                    onDraft={(draft) =>
                                        setDrafts((all) => ({ ...all, [kind.code]: draft }))
                                    }
                                />
                            ))}
                        </section>
                    ))}
                </div>
            )}
        </Card>
    );
}
