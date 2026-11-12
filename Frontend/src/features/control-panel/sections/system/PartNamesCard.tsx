import { useState, type KeyboardEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    catalogApi,
    PLANT_RULES_LIMIT,
    type LaggingCard,
    type LayerLabel,
    type PlantRule,
} from '@/api/catalog.api';
import { catalogKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, useToast } from '@/components/ui';
import { byWhom, laggingLine, NO_RULES, refreshedLine } from './partNamesWords';

/**
 * «Назви деталей» on «Система» («Р-25g-d», 12.11.2026): the plant-wide half of
 * the names a model's parts carry.
 *
 * A layer's label and a name given to a CAD-named part are the plant's, not a
 * card's — the same switch must not be called two things on two tables. Both
 * were reachable only through the API until this card. Three blocks:
 *
 * - the line of models that lag: a rename or a withdrawn rule leaves confirmed
 *   files that still say the old words, and without this line the director
 *   renames a layer and the tables keep the old word — a silent no-op.
 *   «Оновити всі» refreshes card by card and names each refusal;
 * - «Підписи шарів»: the nine labels, renamed in place (Enter saves, Esc
 *   cancels), the server's refusal under the field with the text kept;
 * - «Правила заводу»: the rules in force with «Зняти правило» (no
 *   confirmation: the rule can be made again, and the row moving into
 *   «Зняті правила» is the durable change), the withdrawn ones folded.
 *
 * After every write here the lagging count is asked again, and every open
 * tuning screen re-reads its state.
 */
export default function PartNamesCard() {
    return (
        <Card padding="lg">
            <CardHeader
                title="Назви деталей"
                subtitle="Підписи шарів і правила назв діють для всього заводу: деталь зветься однаково на кожному столі"
            />
            <div className="flex flex-col gap-6">
                <LaggingModels />
                <LayerLabels />
                <PlantRules />
            </div>
        </Card>
    );
}

/** What a write in this card makes stale: the lagging count and every tuning screen. */
function useAfterWrite() {
    const queryClient = useQueryClient();
    return () => {
        void queryClient.invalidateQueries({ queryKey: catalogKeys.lagging() });
        void queryClient.invalidateQueries({ queryKey: catalogKeys.tuningEvery() });
    };
}

const failure = (error: unknown): string =>
    error instanceof Error && error.message
        ? error.message
        : 'Сервер не відповів — спробуйте ще раз';

// --- the models that lag ---------------------------------------------------------

interface RefreshRun {
    done: number;
    total: number;
    refused: { name: string; message: string }[];
    running: boolean;
}

function LaggingModels() {
    const queryClient = useQueryClient();
    const [run, setRun] = useState<RefreshRun | null>(null);
    const { data, error } = useQuery({
        queryKey: catalogKeys.lagging(),
        queryFn: catalogApi.getLaggingModels,
    });

    const refreshAll = async (cards: LaggingCard[]) => {
        const refused: RefreshRun['refused'] = [];
        let done = 0;
        setRun({ done, total: cards.length, refused, running: true });
        // One card at a time: each restamp is a CPU-bound pass on the server,
        // and a refusal of one card must not stop the others.
        for (const card of cards) {
            try {
                await catalogApi.refreshModel(card.battery_id, card.v);
                done += 1;
            } catch (refusal) {
                refused.push({ name: card.name, message: failure(refusal) });
            }
            setRun({ done, total: cards.length, refused: [...refused], running: true });
        }
        setRun({ done, total: cards.length, refused: [...refused], running: false });
        void queryClient.invalidateQueries({ queryKey: catalogKeys.lagging() });
        void queryClient.invalidateQueries({ queryKey: catalogKeys.tuningEvery() });
    };

    if (error && !data) {
        return (
            <p className="m-0 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                Не вдалося перевірити моделі на столах: {failure(error)}
            </p>
        );
    }

    const lagging = data && data.count > 0 ? data : null;
    if (!lagging && !run) return null;

    return (
        <section className="flex flex-col gap-2 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3">
            {lagging && (
                <div className="flex flex-wrap items-center gap-3">
                    <p className="m-0 flex-1 text-sm font-semibold text-ink">
                        {laggingLine(lagging.count)}
                    </p>
                    <Button
                        size="sm"
                        variant="primary"
                        isLoading={run?.running ?? false}
                        disabled={run?.running ?? false}
                        onClick={() => void refreshAll(lagging.cards)}
                    >
                        Оновити всі
                    </Button>
                </div>
            )}
            {lagging?.cut && (
                <p className="m-0 text-xs text-ink-muted">
                    Перевірено {lagging.examined} найдавніше змінених моделей — решту покаже
                    наступна перевірка
                </p>
            )}
            {run && (
                <p className="m-0 text-sm text-ink tabular-nums" aria-live="polite">
                    {refreshedLine(run.done, run.total)}
                </p>
            )}
            {run && run.refused.length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-1 p-0">
                    {run.refused.map((item) => (
                        <li key={item.name} className="text-sm text-danger">
                            «{item.name}»: {item.message}
                        </li>
                    ))}
                </ul>
            )}
        </section>
    );
}

// --- the nine layer labels ---------------------------------------------------------

function LayerLabels() {
    const [editing, setEditing] = useState<string | null>(null);
    const { data, isLoading, error } = useQuery({
        queryKey: catalogKeys.layerLabels(),
        queryFn: catalogApi.getLayerLabels,
    });

    return (
        <section className="flex flex-col gap-2">
            <h3 className="m-0 text-sm font-semibold text-ink">Підписи шарів</h3>
            {isLoading && <Skeleton lines={3} />}
            {error && !data && (
                <p className="m-0 text-sm text-danger">
                    Не вдалося прочитати підписи шарів: {failure(error)}
                </p>
            )}
            {data && (
                <ul className="m-0 flex list-none flex-col gap-1 p-0">
                    {data.map((row) => (
                        <LayerLabelRow
                            key={row.code}
                            row={row}
                            editing={editing === row.code}
                            onEdit={() => setEditing(row.code)}
                            onClose={() => setEditing(null)}
                        />
                    ))}
                </ul>
            )}
        </section>
    );
}

interface LayerLabelRowProps {
    row: LayerLabel;
    editing: boolean;
    onEdit: () => void;
    onClose: () => void;
}

function LayerLabelRow({ row, editing, onEdit, onClose }: LayerLabelRowProps) {
    const queryClient = useQueryClient();
    const afterWrite = useAfterWrite();
    const [text, setText] = useState(row.label_uk);
    const [refusal, setRefusal] = useState<string | null>(null);

    const save = useMutation({
        mutationFn: (label: string | null) => catalogApi.putLayerLabel(row.code, label),
        onSuccess: () => {
            setRefusal(null);
            onClose();
            void queryClient.invalidateQueries({ queryKey: catalogKeys.layerLabels() });
            afterWrite();
        },
        // The field keeps what was typed; the server's sentence stands under it.
        onError: (error: Error) => setRefusal(failure(error)),
    });

    const open = () => {
        setText(row.label_uk);
        setRefusal(null);
        onEdit();
    };
    const cancel = () => {
        setText(row.label_uk);
        setRefusal(null);
        onClose();
    };
    const submit = () => {
        if (text.trim() === row.label_uk) {
            cancel();
            return;
        }
        save.mutate(text);
    };
    const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            submit();
        } else if (event.key === 'Escape') {
            // Esc cancels the rename and nothing else — not the panel around it.
            event.preventDefault();
            event.stopPropagation();
            cancel();
        }
    };

    const renamed = row.label_uk !== row.default_uk;
    const who = row.updated_by_name
        ? `змінив ${byWhom(row.updated_by_name, row.updated_at)}`
        : 'типова назва, ніхто не змінював';

    return (
        <li className="flex flex-col gap-1 rounded-md border border-line bg-surface-raised px-3 py-2">
            {editing ? (
                <div className="flex flex-wrap items-start gap-2">
                    <div className="min-w-[200px] flex-1">
                        <Input
                            aria-label={`Новий підпис шару «${row.default_uk}»`}
                            value={text}
                            maxLength={60}
                            autoFocus
                            inputSize="sm"
                            error={refusal ?? undefined}
                            onChange={(event) => setText(event.target.value)}
                            onKeyDown={onKey}
                        />
                    </div>
                    <Button size="sm" variant="success" isLoading={save.isPending} onClick={submit}>
                        Зберегти підпис
                    </Button>
                    <Button size="sm" variant="ghost" onClick={cancel}>
                        Скасувати
                    </Button>
                </div>
            ) : (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="min-w-0 flex-1 text-sm text-ink">
                        <span className="font-semibold">{row.label_uk}</span>
                        {renamed && (
                            <span className="text-ink-muted"> · типова: {row.default_uk}</span>
                        )}
                    </span>
                    <span className="text-xs text-ink-muted">{who}</span>
                    <Button size="sm" variant="secondary" onClick={open}>
                        Перейменувати
                    </Button>
                    {renamed && (
                        <Button
                            size="sm"
                            variant="ghost"
                            isLoading={save.isPending && save.variables === null}
                            onClick={() => save.mutate(null)}
                        >
                            Повернути типову назву
                        </Button>
                    )}
                </div>
            )}
            {!editing && refusal && <p className="m-0 text-sm text-danger">{refusal}</p>}
        </li>
    );
}

// --- the plant's rules ------------------------------------------------------------

function PlantRules() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const afterWrite = useAfterWrite();
    const [showRetired, setShowRetired] = useState(false);
    const { data, isLoading, error } = useQuery({
        queryKey: catalogKeys.plantRules(),
        queryFn: () => catalogApi.getPlantRules(PLANT_RULES_LIMIT),
    });
    const { data: labels } = useQuery({
        queryKey: catalogKeys.layerLabels(),
        queryFn: catalogApi.getLayerLabels,
    });
    const labelOf = new Map((labels ?? []).map((row) => [row.code, row.label_uk]));

    const retire = useMutation({
        mutationFn: (rule: PlantRule) => catalogApi.retirePlantRule(rule.id),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: catalogKeys.plantRules() });
            afterWrite();
        },
        onError: (problem: Error) => toast.error(failure(problem), 6000),
    });

    const inForce = (data ?? []).filter((rule) => rule.retired_at === null);
    const retired = (data ?? []).filter((rule) => rule.retired_at !== null);

    const says = (rule: PlantRule) => (
        <span className="min-w-0 flex-1 text-sm text-ink">
            <span className="font-mono text-xs text-ink-muted">{rule.match_key}</span>
            {rule.name_uk && <span className="font-semibold"> → «{rule.name_uk}»</span>}
            {rule.layer_code && (
                <span> · шар «{labelOf.get(rule.layer_code) ?? rule.layer_code}»</span>
            )}
        </span>
    );

    return (
        <section className="flex flex-col gap-2">
            <h3 className="m-0 text-sm font-semibold text-ink">Правила заводу</h3>
            {isLoading && <Skeleton lines={3} />}
            {error && !data && (
                <p className="m-0 text-sm text-danger">
                    Не вдалося прочитати правила заводу: {failure(error)}
                </p>
            )}
            {data && data.length === 0 && <p className="m-0 text-sm text-ink-muted">{NO_RULES}</p>}
            {inForce.length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-1 p-0">
                    {inForce.map((rule) => (
                        <li
                            key={rule.id}
                            className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-line bg-surface-raised px-3 py-2"
                        >
                            {says(rule)}
                            <span className="text-xs text-ink-muted">
                                {rule.state === 'draft' && 'чернетка, ще не на столах · '}
                                {byWhom(rule.created_by_name, rule.created_at)}
                            </span>
                            <Button
                                size="sm"
                                variant="secondary"
                                isLoading={retire.isPending && retire.variables?.id === rule.id}
                                onClick={() => retire.mutate(rule)}
                            >
                                Зняти правило
                            </Button>
                        </li>
                    ))}
                </ul>
            )}
            {retired.length > 0 && (
                <div>
                    <button
                        type="button"
                        aria-expanded={showRetired}
                        onClick={() => setShowRetired((shown) => !shown)}
                        className="text-sm font-semibold text-ink-muted hover:text-ink"
                    >
                        Зняті правила ({retired.length})
                    </button>
                    {showRetired && (
                        <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
                            {retired.map((rule) => (
                                <li
                                    key={rule.id}
                                    className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1"
                                >
                                    {says(rule)}
                                    <span className="text-xs text-ink-muted">
                                        знято: {byWhom(rule.retired_by_name, rule.retired_at)}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            )}
            {data && data.length >= PLANT_RULES_LIMIT && (
                <p className="m-0 text-xs text-ink-muted">Показано останні {PLANT_RULES_LIMIT}</p>
            )}
        </section>
    );
}
