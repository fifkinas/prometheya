import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ScanLine } from 'lucide-react';

import {
    FULL_SCAN_ROUTE,
    productionApi,
    type ScanRoute,
    type StationKind,
} from '@/api/production.api';
import { orderKeys, productionKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Skeleton, useConfirm, useToast } from '@/components/ui';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import { KINDS, PACKING_LAST_WORDS, lastStageWord, routeWords, sameRoute } from './scanRouteWords';

/**
 * «Етапи зі сканером» («ЗВ-0a», owner 12.11.2026).
 *
 * While there are not enough scanners for every bench, the plant scans at
 * some stages only. The ticked set decides three things on the server: what a
 * table requires before it takes a pack, when a pack counts as done for its
 * order, and when the order may ship. The screen holds no copy of that rule —
 * it only names the last ticked stage, because that is the one the owner
 * reads the order's readiness by.
 *
 * The save is confirmed: it recounts the readiness of every order in work at
 * once, and the dialog says how many. A refused save puts the saved set back
 * and says the server's sentence (invariant 29).
 */
export default function ScanRouteCard({ canEdit = true }: { canEdit?: boolean }) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();
    // Null while untouched, so the boxes follow the server's set.
    const [draft, setDraft] = useState<ScanRoute | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const settings = useQuery({
        queryKey: productionKeys.settings(),
        queryFn: () => productionApi.getSettings(),
    });

    const saved = settings.data?.route ?? FULL_SCAN_ROUTE;
    const shown = draft ?? saved;
    const changed = !sameRoute(shown, saved);
    const last = lastStageWord(shown);

    const save = useMutation({
        mutationFn: (route: ScanRoute) => productionApi.setRoute(route),
        onSuccess: (result) => {
            queryClient.setQueryData(productionKeys.settings(), result);
            setDraft(null);
            setFailure(null);
            toast.success(
                `Етапи зі сканером збережено: ${routeWords(result.route ?? FULL_SCAN_ROUTE)}`,
            );
        },
        onError: (err) => {
            setDraft(null);
            setFailure(stationErrorText(err));
        },
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
        },
    });

    const toggle = (kind: StationKind) => {
        setFailure(null);
        setDraft({ ...shown, [kind]: !shown[kind] });
    };

    const submit = async () => {
        if (!last) return;
        const inWork = settings.data?.orders_in_work ?? 0;
        const ok = await confirm({
            title: 'Змінити етапи зі сканером?',
            message: (
                <div className="flex flex-col gap-1">
                    <span>Було: {routeWords(saved)}</span>
                    <span>Стане: {routeWords(shown)}</span>
                    <span>
                        Замовлень у роботі: {inWork} — їхня готовність перерахується одразу.
                    </span>
                </div>
            ),
            confirmLabel: 'Зберегти етапи',
        });
        if (ok) save.mutate(shown);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <ScanLine size={16} aria-hidden="true" />
                        Етапи зі сканером
                    </span>
                }
                subtitle={
                    canEdit
                        ? 'Позначте етапи, де вироби сканують. Від цього залежить, що приймає стіл і коли замовлення готове до відвантаження.'
                        : undefined
                }
            />

            {failure && (
                <p role="alert" className="mb-3 text-sm font-semibold text-danger">
                    {failure}
                </p>
            )}

            {settings.isPending ? (
                <Skeleton lines={2} />
            ) : settings.isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(settings.error)}
                </p>
            ) : !canEdit ? (
                <p className="text-sm text-ink">Скануємо на етапах: {routeWords(saved)}</p>
            ) : (
                <div className="flex flex-col gap-3">
                    <fieldset className="flex flex-wrap gap-x-5 gap-y-2">
                        <legend className="sr-only">Етапи зі сканером</legend>
                        {KINDS.map((kind) => (
                            <label
                                key={kind}
                                className="flex cursor-pointer items-center gap-2 text-sm text-ink"
                            >
                                <input
                                    type="checkbox"
                                    className="accent-accent"
                                    checked={shown[kind]}
                                    disabled={save.isPending}
                                    onChange={() => toggle(kind)}
                                />
                                {STATION_KIND_LABELS[kind]}
                            </label>
                        ))}
                    </fieldset>

                    {shown.packing && <p className="text-sm text-ink">{PACKING_LAST_WORDS}</p>}

                    {last ? (
                        <p className="text-sm text-ink-muted">
                            Замовлення готове, коли всі вироби пройшли етап «{last}». Етапи без
                            позначки можна сканувати, але їх ніхто не вимагає.
                        </p>
                    ) : (
                        <p className="text-sm font-semibold text-danger">
                            Потрібен хоча б один етап
                        </p>
                    )}

                    {changed && (
                        <div>
                            <Button
                                onClick={() => void submit()}
                                disabled={!last || save.isPending}
                                isLoading={save.isPending}
                            >
                                Зберегти етапи
                            </Button>
                        </div>
                    )}
                </div>
            )}
        </Card>
    );
}
