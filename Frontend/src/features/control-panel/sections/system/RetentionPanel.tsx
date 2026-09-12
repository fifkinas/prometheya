import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive } from 'lucide-react';

import { directorApi, type RetentionSettings, type RetentionWindow } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';

/**
 * «Зберігання даних» — the second card of «Система» («К-N5», 11.09.2026).
 *
 * Four windows the plant's nightly cleanups measure from, and a list of what
 * no window reaches. Every one of the four used to be a Python constant or an
 * environment variable, so shortening the journal by a fortnight was a deploy.
 *
 * The card refuses an out-of-range value before the request rather than after
 * it, and it is told what the ranges are: the floors are CHECKs on the row and
 * the GET carries them beside the values, sentence included, so the browser
 * and PostgreSQL cannot give the person two different answers and a floor
 * moved by a later migration needs no change here. «Зберегти» stays disabled
 * while anything is out of range or nothing has moved — a button that can
 * only fail is worse than no button.
 *
 * The read-only list underneath is the half of the answer the fields cannot
 * give. What is kept forever has no column here and no knob anywhere, which
 * is exactly why it has to be printed next to the ones that do.
 */

type Draft = Record<RetentionWindow, number>;

// What each window is called and what it actually reaches. The range in front
// of the explanation is composed from the bounds the GET sent, so these strings
// carry no number that can go stale.
const FIELDS: readonly {
    id: RetentionWindow;
    label: string;
    explain: string;
}[] = [
    {
        id: 'shift_days',
        label: 'Зміни, днів',
        explain: 'Видаляються лише вивантажені зміни.',
    },
    {
        id: 'worker_journal_days',
        label: 'Журнал працівника, днів',
        explain: 'Разом із історією змін явки — це один екран.',
    },
    {
        id: 'cosmetic_journal_days',
        label: 'Косметичні записи журналу, днів',
        explain: 'Це фото, контакти і скидання пароля; решта журналу не видаляється.',
    },
    {
        id: 'session_history_days',
        label: 'Історія сеансів, днів',
        // Both halves matter and both were wrong in the first draft: the
        // cleanup counts from `last_seen_at`, not from the login, and it
        // deletes only rows already revoked or past their expiry.
        explain: 'Рахується від останнього використання пристрою; активний сеанс не видаляється.',
    },
];

const KEEP_FOREVER =
    'Зберігається назавжди: зарплатні відомості, журнал дій (крім косметичних записів), ' +
    'складські рухи, фото і 3D-моделі каталогу, запити працівників';

const windowsOf = (settings: RetentionSettings): Draft => ({
    shift_days: settings.shift_days,
    worker_journal_days: settings.worker_journal_days,
    cosmetic_journal_days: settings.cosmetic_journal_days,
    session_history_days: settings.session_history_days,
});

export default function RetentionPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const { data, isLoading, isError } = useQuery({
        queryKey: directorKeys.retentionSettings(),
        queryFn: directorApi.getRetentionSettings,
    });

    // Null until somebody types. What is on screen is the server's answer
    // until then, and goes back to being the server's answer after a save
    // (invariant 29) rather than staying whatever was in the boxes.
    const [draft, setDraft] = useState<Draft | null>(null);

    const save = useMutation({
        mutationFn: (patch: Partial<Draft>) => directorApi.saveRetentionSettings(patch),
        onSuccess: (answer) => {
            setDraft(null);
            queryClient.setQueryData(directorKeys.retentionSettings(), answer);
            toast.success(
                answer.changed ? 'Терміни зберігання збережено' : 'Терміни зберігання не змінилися',
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти терміни зберігання', 6000),
    });

    const saved = data ? windowsOf(data) : null;
    const shown = draft ?? saved;
    // The ranges and their sentences arrive with the values; there is no copy
    // of them here to disagree with the CHECKs.
    const bounds = data?.bounds;

    const outOfRange = (id: RetentionWindow): string | undefined => {
        if (!shown || !bounds) return undefined;
        const bound = bounds[id];
        return shown[id] < bound.min || shown[id] > bound.max ? bound.message : undefined;
    };

    const moved = shown && saved ? FIELDS.filter((f) => shown[f.id] !== saved[f.id]) : [];
    const refused = shown ? FIELDS.filter((f) => outOfRange(f.id)) : [];

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Archive size={16} aria-hidden="true" />
                        Зберігання даних
                    </span>
                }
                subtitle="Через скільки днів нічні очищення видаляють ці записи"
                action={
                    <Button
                        variant="success"
                        size="sm"
                        disabled={moved.length === 0 || refused.length > 0}
                        isLoading={save.isPending}
                        onClick={() => {
                            if (!shown) return;
                            save.mutate(Object.fromEntries(moved.map((f) => [f.id, shown[f.id]])));
                        }}
                    >
                        Зберегти
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={4} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати терміни зберігання: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {shown && bounds && (
                <div className="flex flex-col gap-5">
                    <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
                        {FIELDS.map((field) => {
                            const bound = bounds[field.id];
                            return (
                                <Input
                                    key={field.id}
                                    type="number"
                                    inputSize="sm"
                                    label={field.label}
                                    hint={`Від ${bound.min} до ${bound.max}. ${field.explain}`}
                                    error={outOfRange(field.id)}
                                    min={bound.min}
                                    max={bound.max}
                                    value={shown[field.id]}
                                    onChange={(event) =>
                                        setDraft({
                                            ...shown,
                                            // An emptied box is nought, which is
                                            // under every floor: the field then
                                            // says which floor it is under instead
                                            // of silently keeping the old number.
                                            [field.id]: Number(event.target.value || 0),
                                        })
                                    }
                                />
                            );
                        })}
                    </div>

                    <p className="rounded-lg border border-line bg-surface-raised/40 px-4 py-3 text-sm text-ink-muted">
                        {KEEP_FOREVER}
                    </p>
                </div>
            )}
        </Card>
    );
}
