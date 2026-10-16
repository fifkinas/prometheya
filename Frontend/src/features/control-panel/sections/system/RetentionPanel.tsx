import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive } from 'lucide-react';

import { directorApi, type RetentionSettings, type RetentionWindow } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';

/**
 * «Зберігання даних» — the second card of «Система» («К-N5», 11.09.2026).
 *
 * One window, and the rule above it. «К-N5» put four windows here; «Ш-1»
 * (owner, 16.10.2026: «нічого не видаляється») took the three business ones
 * away — shifts, attendance, output and both journals are kept for all time.
 * What is left is the technical one, finished device sessions, and the
 * sentence above the field says which records are still deleted and when.
 *
 * The card refuses an out-of-range value before the request rather than after
 * it, and it is told what the ranges are: the floors are CHECKs on the row and
 * the GET carries them beside the values, sentence included, so the browser
 * and PostgreSQL cannot give the person two different answers and a floor
 * moved by a later migration needs no change here. «Зберегти» stays disabled
 * while anything is out of range or nothing has moved — a button that can
 * only fail is worse than no button.
 *
 * The rule sentence is the half of the answer the field cannot give: what is
 * kept forever has no column here and no knob anywhere, which is exactly why
 * it has to be printed next to the one that does.
 */

type Draft = Record<RetentionWindow, number>;

// What the window is called and what it actually reaches. The range in front
// of the explanation is composed from the bounds the GET sent, so these strings
// carry no number that can go stale.
const FIELDS: readonly {
    id: RetentionWindow;
    label: string;
    explain: string;
}[] = [
    {
        id: 'session_history_days',
        label: 'Історія сеансів, днів',
        // Both halves matter and both were wrong in the first draft: the
        // cleanup counts from `last_seen_at`, not from the login, and it
        // deletes only rows already revoked or past their expiry.
        explain: 'Рахується від останнього використання пристрою; активний сеанс не видаляється.',
    },
];

// The owner's rule of 16.10.2026, printed above the one field. The 30 days
// for absent devices is a constant in `device_admin.forget_absent_devices`,
// not a setting, which is why it is spelled out here and not in a field.
const THE_RULE =
    'Журнал, зміни, явка і виробіток зберігаються назавжди (правило власника, 16.10.2026). ' +
    'Видаляються лише технічні записи: сеанси за вікном нижче і зниклі пристрої через 30 днів.';

const windowsOf = (settings: RetentionSettings): Draft => ({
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
                answer.changed
                    ? 'Термін історії сеансів збережено'
                    : 'Термін історії сеансів не змінився',
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти термін історії сеансів', 6000),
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
                subtitle="Що сайт зберігає назавжди і що видаляє нічне очищення"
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

            {isLoading && <Skeleton lines={2} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати термін зберігання: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {shown && bounds && (
                <div className="flex flex-col gap-5">
                    <p className="rounded-lg border border-line bg-surface-raised/40 px-4 py-3 text-sm text-ink">
                        {THE_RULE}
                    </p>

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
                </div>
            )}
        </Card>
    );
}
