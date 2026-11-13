import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    directorApi,
    type QualityAlertRow,
    type QualityAlerts,
    type QualityAlertSettings,
    type QualityAlertThresholds,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Input,
    LoadFailed,
    useToast,
} from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { kyivDayClock } from '@/features/control-panel/sections/production/kyivClock';
import { todayKyivISO } from '@/lib/date';
import { plural } from '@/lib/plural';

type Field = keyof QualityAlertThresholds;

const FIELDS: { key: Field; label: string }[] = [
    { key: 'defect_alert_percent', label: 'Частка браку, %' },
    { key: 'defect_alert_window_days', label: 'Рахувати за, днів' },
    { key: 'refusal_streak', label: 'Відмов сканів поспіль' },
];

/** The rule as it stands, in the server's numbers. */
function ruleText(settings: QualityAlertSettings): string {
    const days = settings.defect_alert_window_days;
    const streak = settings.refusal_streak;
    const packs = settings.min_packs;
    return (
        `Бригадир отримує сигнал, коли брак людини або виробу за ${days} ` +
        `${plural(days, 'день', 'дні', 'днів')} сягає ${settings.defect_alert_percent} % ` +
        `(якщо виготовлено щонайменше ${packs} ${plural(packs, 'пакет', 'пакети', 'пакетів')}), ` +
        `і коли стіл дає ${streak} ${plural(streak, 'відмову', 'відмови', 'відмов')} сканів поспіль.`
    );
}

function recipientsText(row: QualityAlertRow): string {
    if (row.recipients === 0) {
        return 'Не надіслано нікому: адресатів у Telegram немає або вони вимкнули цей сигнал';
    }
    return `Отримали: ${row.recipients} ${plural(row.recipients, 'людина', 'людини', 'людей')}`;
}

/**
 * «Пороги сигналів»: three numbers the production lead edits; everyone who
 * reads «Якість» sees the rule they make. The server's sentence for a value
 * out of range is shown word for word — the form checks only that each field
 * holds a whole number, so the two can never disagree about the range.
 */
function Thresholds({
    settings,
    canEdit,
    periodKey,
}: {
    settings: QualityAlertSettings;
    canEdit: boolean;
    periodKey: readonly unknown[];
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    // What was typed per field, or absent while the field shows the stored value.
    const [typed, setTyped] = useState<Partial<Record<Field, string>>>({});
    const [failure, setFailure] = useState<string | null>(null);

    const valueOf = (key: Field) => typed[key] ?? String(settings[key]);
    const next: QualityAlertThresholds = {
        defect_alert_percent: Number(valueOf('defect_alert_percent')),
        defect_alert_window_days: Number(valueOf('defect_alert_window_days')),
        refusal_streak: Number(valueOf('refusal_streak')),
    };
    const unreadable = FIELDS.some(
        ({ key }) => valueOf(key).trim() === '' || !Number.isInteger(next[key]),
    );
    const unchanged = FIELDS.every(({ key }) => next[key] === settings[key]);

    const save = useMutation({
        mutationFn: (values: QualityAlertThresholds) => directorApi.setQualityAlerts(values),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData<QualityAlerts>(periodKey, (old) =>
                old ? { ...old, settings: answer } : old,
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.qualityAlertsAll() });
            setTyped({});
            toast.success(
                `Пороги сигналів збережено: ${answer.defect_alert_percent} % за ` +
                    `${answer.defect_alert_window_days} дн., ${answer.refusal_streak} ` +
                    `${plural(answer.refusal_streak, 'відмова', 'відмови', 'відмов')} поспіль.`,
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
    });

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (unreadable) {
            setFailure('Введіть ціле число в кожне з трьох полів.');
            return;
        }
        save.mutate(next);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title="Пороги сигналів"
                subtitle={
                    canEdit
                        ? ruleText(settings)
                        : `${ruleText(settings)} Змінює той, хто керує виробництвом.`
                }
            />
            {canEdit && (
                <form onSubmit={submit} className="flex flex-col gap-3">
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        {FIELDS.map(({ key, label }) => (
                            <Input
                                key={key}
                                inputSize="sm"
                                type="number"
                                inputMode="numeric"
                                step={1}
                                label={label}
                                value={valueOf(key)}
                                onChange={(e) =>
                                    setTyped((prev) => ({ ...prev, [key]: e.target.value }))
                                }
                            />
                        ))}
                    </div>
                    <div>
                        <Button
                            type="submit"
                            size="sm"
                            variant="primary"
                            isLoading={save.isPending}
                            disabled={unchanged}
                        >
                            Зберегти пороги сигналів
                        </Button>
                    </div>
                    {failure && (
                        <p role="alert" className="text-sm font-semibold text-danger">
                            {failure}
                        </p>
                    )}
                </form>
            )}
        </Card>
    );
}

function AlertList({
    alerts,
    settings,
}: {
    alerts: QualityAlerts['alerts'];
    /** The rule as one read-only line, or absent where the editor already states it. */
    settings?: QualityAlertSettings | undefined;
}) {
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title="Надіслані сигнали"
                subtitle="Що бригадири отримали в Telegram за обраний період, найновіші зверху."
            />
            {settings && (
                <p className="mb-3 text-sm text-ink-muted">
                    {ruleText(settings)} Пороги змінюються на вкладці «Налаштування».
                </p>
            )}
            {alerts.rows.length === 0 ? (
                <EmptyState
                    title="За період сигналів не було"
                    description="Сигнал з’являється тут тієї ж миті, коли його надіслано."
                />
            ) : (
                <>
                    <ul className="flex flex-col">
                        {alerts.rows.map((row) => (
                            <li
                                key={row.id}
                                className="flex min-w-0 flex-col gap-1 border-b border-line py-3 last:border-b-0"
                            >
                                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                                    <span className="tnum text-sm font-semibold text-ink">
                                        {kyivDayClock(row.at)}
                                    </span>
                                    <Badge
                                        size="sm"
                                        tone={row.kind === 'streak' ? 'warning' : 'danger'}
                                    >
                                        {row.kind_label}
                                    </Badge>
                                    <span className="text-sm text-ink-muted">
                                        {recipientsText(row)}
                                    </span>
                                </div>
                                <p className="min-w-0 break-words text-sm text-ink">{row.text}</p>
                            </li>
                        ))}
                    </ul>
                    {alerts.rows.length < alerts.total && (
                        <p className="mt-3 text-sm text-ink-muted">
                            Показано останні {alerts.rows.length} із {alerts.total}. Звузьте період,
                            щоб побачити решту.
                        </p>
                    )}
                </>
            )}
        </Card>
    );
}

function Loading({ text }: { text: string }) {
    return (
        <Card padding="lg">
            <div className="py-6 text-center text-sm font-semibold text-ink-subtle">{text}</div>
        </Card>
    );
}

interface QualityAlertsPanelProps {
    from: string;
    to: string;
    /**
     * Whether the list carries the rule as one read-only line. Off where the
     * threshold editor is drawn on the same screen and states the rule itself.
     */
    showRule?: boolean | undefined;
}

/**
 * «Сигнали якості» on «Якість › Показники» («АВ-1»): what was sent over the
 * period, under the rule that sent it. The thresholds are edited on
 * «Налаштування» (P-105b, R7) — see `QualityThresholdsPanel`.
 *
 * The query shares its key with the tab, which colours the period's share by
 * the same stored percent — one request answers both.
 */
export default function QualityAlertsPanel({ from, to, showRule = true }: QualityAlertsPanelProps) {
    const { data, isPending, isError, refetch, isFetching } = useQuery({
        queryKey: directorKeys.qualityAlerts(from, to),
        queryFn: () => directorApi.getQualityAlerts(from, to),
    });

    if (isError) {
        return (
            <Card padding="lg">
                <LoadFailed
                    text="Не вдалося завантажити сигнали якості."
                    onRetry={() => void refetch()}
                    busy={isFetching}
                />
            </Card>
        );
    }
    if (isPending) return <Loading text="Завантаження сигналів…" />;
    return <AlertList alerts={data.alerts} settings={showRule ? data.settings : undefined} />;
}

/**
 * «Пороги сигналів» on «Якість › Налаштування» (P-105b, R7).
 *
 * The thresholds have no period, but the only route that reads them answers
 * per period; today's (Kyiv) range is the cheapest question it accepts. A save
 * writes this key and invalidates the whole `qualityAlertsAll` prefix, so the
 * figures tab's period refetches with the new rule too.
 */
export function QualityThresholdsPanel({
    canEdit,
}: {
    /** manage_production: the permission the save route requires. */
    canEdit: boolean;
}) {
    const today = todayKyivISO();
    const todayKey = directorKeys.qualityAlerts(today, today);
    const { data, isPending, isError, refetch, isFetching } = useQuery({
        queryKey: todayKey,
        queryFn: () => directorApi.getQualityAlerts(today, today),
    });

    if (isError) {
        return (
            <Card padding="lg">
                <LoadFailed
                    text="Не вдалося завантажити сигнали якості."
                    onRetry={() => void refetch()}
                    busy={isFetching}
                />
            </Card>
        );
    }
    if (isPending) return <Loading text="Завантаження сигналів…" />;
    return <Thresholds settings={data.settings} canEdit={canEdit} periodKey={todayKey} />;
}
