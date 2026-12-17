import { useState, type KeyboardEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AlertCircle, ChevronDown, ChevronRight, Eye, EyeOff, Pencil } from 'lucide-react';

import {
    catalogApi,
    type LayerState,
    type StageView,
    type TuningGroup,
    type TuningSubject,
} from '@/api/catalog.api';
import { ApiError } from '@/api/client';
import { catalogKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';

import type { PartState } from './partStates';
import { STATE_WORDS } from './stageViews';
import { isDanger, partRows, partsWord, reasonWords, ruleFor, type Tree } from './tuningLogic';

/** Which editor is open: a whole group, or one opened part of it. */
export interface EditTarget {
    part: string;
    pid: number | null;
    /** Which field takes the focus: the name, or «Шар» after «Змінити шар». */
    focus: 'name' | 'layer';
}

export interface EditorContext {
    batteryId: number;
    subject: TuningSubject;
    geometrySha: string;
    layers: readonly { code: string; label_uk: string }[];
}

export interface TuningTreeProps {
    tree: Tree;
    query: string;
    filterMarked: boolean;
    openLayers: ReadonlySet<string>;
    onToggleLayer: (code: string) => void;
    hiddenLayers: ReadonlySet<string>;
    onLayerEye: (code: string) => void;
    own: ReadonlyMap<number, PartState>;
    onGroupEye: (group: TuningGroup) => void;
    onPartEye: (pid: number) => void;
    openGroups: ReadonlySet<string>;
    onToggleGroup: (part: string) => void;
    selected: string | null;
    onSelect: (group: TuningGroup) => void;
    editing: EditTarget | null;
    onEdit: (target: EditTarget | null) => void;
    context: EditorContext;
    /** The rows register here, so a pick in the scene can scroll its row into view. */
    rowRef: (part: string, element: HTMLElement | null) => void;
    /**
     * The view being edited while a stage is chosen («Р-25g-c»): each layer
     * row then carries the three-way control instead of its eye. Null or
     * absent, the plain eyes.
     */
    layerStates?: StageView | null | undefined;
    onLayerState?: ((code: string, state: LayerState) => void) | undefined;
}

/** The "було: …" line: only the fields the draft changed, each with its old value. */
function wasWords(group: TuningGroup): string | null {
    const was = group.was;
    if (!was) return null;
    const changed: string[] = [];
    if (was.name_uk !== group.name_uk) changed.push(`назва «${was.name_uk}»`);
    if (was.layer !== group.layer) changed.push(`шар «${was.layer_label}»`);
    return changed.length ? `було: ${changed.join(', ')}` : null;
}

function MarkChip({ group }: { group: TuningGroup }) {
    if (group.mark === null) return null;
    const words =
        group.mark === 'unnamed'
            ? 'Без назви - назвіть деталь'
            : group.mark === 'unrecognised'
              ? 'Не розпізнано - оберіть шар'
              : `Шар вгадано за словом «${group.guessed_word ?? ''}» - перевірте`;
    const tone = isDanger(group.mark)
        ? 'border-danger/40 bg-danger/10 text-danger'
        : 'border-warning/40 bg-warning/15 text-warning';
    return (
        <span
            className={`inline-flex items-center gap-1 rounded-sm border px-2 py-0.5 text-xs font-semibold ${tone}`}
        >
            <AlertCircle size={14} aria-hidden="true" />
            {words}
        </span>
    );
}

function DraftChip({ words }: { words: string | null }) {
    return (
        <span className="inline-flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-sm border border-info/40 bg-info/10 px-2 py-0.5 font-semibold text-info">
                чернетка
            </span>
            {words && <span className="text-ink-muted">{words}</span>}
        </span>
    );
}

const LAYER_STATES: readonly LayerState[] = ['shown', 'ghost', 'hidden'];

/** The three-way control of a layer row under a stage: one choice of three, never none. */
function LayerStateControl({
    name,
    value,
    onChange,
}: {
    name: string;
    value: LayerState;
    onChange: (state: LayerState) => void;
}) {
    return (
        <div
            role="radiogroup"
            aria-label={`Шар «${name}» у вигляді`}
            className="flex shrink-0 overflow-hidden rounded-md border border-line-strong"
        >
            {LAYER_STATES.map((state) => (
                <button
                    key={state}
                    type="button"
                    role="radio"
                    aria-checked={value === state}
                    onClick={() => onChange(state)}
                    className={`min-h-8 px-2 text-xs ${value === state ? 'bg-accent/10 text-accent-text font-semibold ring-1 ring-accent ring-inset' : 'text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                >
                    {STATE_WORDS[state]}
                </button>
            ))}
        </div>
    );
}

function EyeButton({
    shown,
    name,
    onClick,
}: {
    shown: boolean;
    name: string;
    onClick: () => void;
}) {
    return (
        <button
            type="button"
            aria-pressed={shown}
            aria-label={shown ? `Сховати «${name}»` : `Показати «${name}»`}
            onClick={onClick}
            className="flex size-8 shrink-0 items-center justify-center rounded-sm text-ink-muted hover:bg-surface-hover hover:text-ink"
        >
            {shown ? <Eye size={16} aria-hidden="true" /> : <EyeOff size={16} aria-hidden="true" />}
        </button>
    );
}

/**
 * The editor in the row (M3): the name on the tables and «Шар».
 *
 * Enter saves, Esc cancels and does nothing else. One request per save. A
 * refusal stands under the field and the field keeps what was typed; the
 * editor closes only after the server said yes and the tree was read again,
 * so the row it gives way to already shows the new values with «чернетка».
 */
function PartEditor({
    group,
    pid,
    focus,
    context,
    onClose,
}: {
    group: TuningGroup;
    pid: number | null;
    focus: 'name' | 'layer';
    context: EditorContext;
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const member = pid === null ? undefined : group.members.find((entry) => entry.pid === pid);
    // «Р-25h»: why this one part is in its layer, so a correction knows what to change.
    const reason = pid === null ? null : reasonWords(group, pid);
    const [name, setName] = useState(member?.name_uk ?? group.name_uk);
    const [layer, setLayer] = useState(member?.layer ?? group.layer);
    const [cardOnly, setCardOnly] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);

    const save = async () => {
        if (busy) return;
        const body = ruleFor({
            group,
            pid,
            name,
            layer,
            cardOnly,
            subject: context.subject,
            geometrySha: context.geometrySha,
        });
        if (body === null) {
            onClose();
            return;
        }
        setBusy(true);
        setError(null);
        try {
            await catalogApi.putTuningRule(context.batteryId, body);
            await queryClient.invalidateQueries({
                queryKey: catalogKeys.tuningAll(context.batteryId),
            });
            onClose();
        } catch (failure) {
            setError(
                failure instanceof ApiError
                    ? failure.message
                    : 'Немає звʼязку з сервером - назву не збережено. Спробуйте ще раз.',
            );
        } finally {
            setBusy(false);
        }
    };

    const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === 'Escape') {
            event.stopPropagation();
            event.preventDefault();
            onClose();
        }
    };

    const nameId = `tuning-name-${group.part}-${pid ?? 'group'}`;
    const layerId = `tuning-layer-${group.part}-${pid ?? 'group'}`;
    const errorId = `${nameId}-error`;
    const many = group.count > 1 ? `Одна назва на всі ${partsWord(group.count)} групи. ` : '';

    return (
        // The keydown here only catches Esc bubbling from the two fields.
        // eslint-disable-next-line jsx-a11y/no-static-element-interactions
        <div className="flex flex-col gap-3 pt-2" onKeyDown={onKeyDown}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,180px)]">
                <div className="flex min-w-0 flex-col gap-1">
                    <label htmlFor={nameId} className="text-xs font-semibold text-ink">
                        Назва на столах
                    </label>
                    <input
                        id={nameId}
                        value={name}
                        onChange={(event) => setName(event.target.value)}
                        onKeyDown={(event) => {
                            if (event.key === 'Enter') {
                                event.preventDefault();
                                void save();
                            }
                        }}
                        // The field is the reason the row opened.
                        autoFocus={focus === 'name'}
                        aria-invalid={error !== null}
                        aria-describedby={error ? errorId : undefined}
                        className="min-h-11 rounded-md border border-line-strong bg-surface px-3 text-base text-ink focus:border-accent focus:outline-none"
                    />
                </div>
                <div className="flex min-w-0 flex-col gap-1">
                    <label htmlFor={layerId} className="text-xs font-semibold text-ink">
                        Шар
                    </label>
                    <select
                        id={layerId}
                        value={layer}
                        onChange={(event) => setLayer(event.target.value)}
                        autoFocus={focus === 'layer'}
                        className="min-h-11 rounded-md border border-line-strong bg-surface px-3 text-base text-ink focus:border-accent focus:outline-none"
                    >
                        {context.layers.map((option) => (
                            <option key={option.code} value={option.code}>
                                {option.label_uk}
                            </option>
                        ))}
                    </select>
                </div>
            </div>

            {error && (
                <p id={errorId} role="alert" className="text-sm text-danger">
                    {error}
                </p>
            )}

            {pid !== null ? (
                <>
                    {reason && (
                        <p className="text-xs text-ink-muted">Чому в цьому шарі: {reason}</p>
                    )}
                    <p className="text-xs text-ink-muted">
                        Діє лише для цього файлу моделі: після нового завантаження назву однієї
                        деталі треба дати знову.
                    </p>
                </>
            ) : group.match_kind === 'appearance' ? (
                <p className="text-xs text-ink-muted">
                    {many}Правило за виглядом «{group.match_key}» діє лише для цього виробу: на
                    іншій батареї той самий колір із CAD може бути чим завгодно.
                </p>
            ) : (
                <div className="flex flex-col gap-2">
                    <label className="flex items-center gap-2 text-sm text-ink">
                        <input
                            type="checkbox"
                            checked={cardOnly}
                            onChange={(event) => setCardOnly(event.target.checked)}
                            className="size-4 accent-accent"
                        />
                        лише для цього виробу
                    </label>
                    <p className="text-xs text-ink-muted">
                        {many}
                        {cardOnly
                            ? 'Назва й шар діятимуть лише для цього виробу.'
                            : `Без галочки назва й шар діятимуть для всього заводу: деталь «${group.cad_name}» отримає їх на кожній батареї.`}
                    </p>
                </div>
            )}

            <div className="flex flex-wrap gap-2">
                <Button size="sm" isLoading={busy} disabled={busy} onClick={() => void save()}>
                    Зберегти назву й шар
                </Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={onClose}>
                    Скасувати
                </Button>
            </div>
        </div>
    );
}

/**
 * The tree: layer → group → part (M1). Counts are in parts. The display state
 * (eyes, what is open, the selection) is the screen's, in React; nothing in
 * here is saved except through the editor.
 */
export function TuningTree({
    tree,
    query,
    filterMarked,
    openLayers,
    onToggleLayer,
    hiddenLayers,
    onLayerEye,
    own,
    onGroupEye,
    onPartEye,
    openGroups,
    onToggleGroup,
    selected,
    onSelect,
    editing,
    onEdit,
    context,
    rowRef,
    layerStates = null,
    onLayerState,
}: TuningTreeProps) {
    if (tree.layers.length === 0) {
        return (
            <p className="px-4 py-6 text-center text-sm text-ink-muted">
                {query.trim()
                    ? `Нічого не знайдено за «${query.trim()}»`
                    : filterMarked
                      ? 'Усі деталі мають назву й шар'
                      : 'У моделі немає деталей'}
            </p>
        );
    }

    return (
        <ul className="flex flex-col">
            {tree.layers.map((layer) => {
                // A search opens every layer it found something in: a match
                // behind a closed heading is a match nobody sees.
                const open = openLayers.has(layer.code) || query.trim() !== '';
                const layerState: LayerState | null =
                    layerStates === null ? null : (layerStates[layer.code] ?? 'shown');
                const layerShown =
                    layerState === null ? !hiddenLayers.has(layer.code) : layerState !== 'hidden';
                return (
                    <li key={layer.code} className="border-b border-line">
                        <div className="flex items-center gap-1 px-2 py-1.5">
                            <button
                                type="button"
                                aria-expanded={open}
                                onClick={() => onToggleLayer(layer.code)}
                                className="flex size-8 shrink-0 items-center justify-center rounded-sm text-ink-muted hover:bg-surface-hover"
                                aria-label={
                                    open
                                        ? `Згорнути шар «${layer.label}»`
                                        : `Розгорнути шар «${layer.label}»`
                                }
                            >
                                {open ? (
                                    <ChevronDown size={16} aria-hidden="true" />
                                ) : (
                                    <ChevronRight size={16} aria-hidden="true" />
                                )}
                            </button>
                            {layerState === null && (
                                <EyeButton
                                    shown={layerShown}
                                    name={layer.label}
                                    onClick={() => onLayerEye(layer.code)}
                                />
                            )}
                            <span
                                className={`min-w-0 flex-1 truncate text-sm font-semibold ${layerShown ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {layer.label}
                            </span>
                            <span className="text-sm text-ink-muted tnum">{layer.parts}</span>
                            {layerState !== null && onLayerState && (
                                <LayerStateControl
                                    name={layer.label}
                                    value={layerState}
                                    onChange={(state) => onLayerState(layer.code, state)}
                                />
                            )}
                        </div>

                        {open && (
                            <ul className="flex flex-col pb-1">
                                {layer.groups.map((group) => (
                                    <GroupRow
                                        key={group.part}
                                        group={group}
                                        layerShown={layerShown}
                                        own={own}
                                        onGroupEye={onGroupEye}
                                        onPartEye={onPartEye}
                                        expanded={openGroups.has(group.part)}
                                        onToggle={() => onToggleGroup(group.part)}
                                        selected={selected === group.part}
                                        onSelect={() => onSelect(group)}
                                        editing={editing?.part === group.part ? editing : null}
                                        onEdit={onEdit}
                                        context={context}
                                        rowRef={rowRef}
                                    />
                                ))}
                            </ul>
                        )}
                    </li>
                );
            })}
        </ul>
    );
}

interface GroupRowProps {
    group: TuningGroup;
    layerShown: boolean;
    own: ReadonlyMap<number, PartState>;
    onGroupEye: (group: TuningGroup) => void;
    onPartEye: (pid: number) => void;
    expanded: boolean;
    onToggle: () => void;
    selected: boolean;
    onSelect: () => void;
    editing: EditTarget | null;
    onEdit: (target: EditTarget | null) => void;
    context: EditorContext;
    rowRef: (part: string, element: HTMLElement | null) => void;
}

function GroupRow({
    group,
    layerShown,
    own,
    onGroupEye,
    onPartEye,
    expanded,
    onToggle,
    selected,
    onSelect,
    editing,
    onEdit,
    context,
    rowRef,
}: GroupRowProps) {
    const groupShown = layerShown && group.pids.some((pid) => own.get(pid) !== 'hidden');
    const danger = isDanger(group.mark);
    const editingGroup = editing !== null && editing.pid === null;
    const close = () => onEdit(null);

    return (
        <li
            ref={(element) => rowRef(group.part, element)}
            className={`ml-3 border-l-2 ${danger ? 'border-danger' : selected ? 'border-accent' : 'border-transparent'} ${selected || editingGroup ? 'bg-accent/10' : ''}`}
        >
            <div className="flex items-start gap-1 px-2 py-1.5">
                {group.count > 1 ? (
                    <button
                        type="button"
                        aria-expanded={expanded}
                        onClick={onToggle}
                        aria-label={
                            expanded
                                ? `Згорнути деталі «${group.name_uk}»`
                                : `Розгорнути ${partsWord(group.count)} «${group.name_uk}»`
                        }
                        className="flex size-8 shrink-0 items-center justify-center rounded-sm text-ink-muted hover:bg-surface-hover"
                    >
                        {expanded ? (
                            <ChevronDown size={16} aria-hidden="true" />
                        ) : (
                            <ChevronRight size={16} aria-hidden="true" />
                        )}
                    </button>
                ) : (
                    <span className="size-8 shrink-0" aria-hidden="true" />
                )}
                <EyeButton
                    shown={groupShown}
                    name={group.name_uk}
                    onClick={() => onGroupEye(group)}
                />
                <div className="flex min-w-0 flex-1 flex-col">
                    <button
                        type="button"
                        onClick={() => onEdit({ part: group.part, pid: null, focus: 'name' })}
                        className={`self-start text-left text-base font-semibold hover:underline ${danger ? 'text-danger' : 'text-ink'}`}
                        aria-label={`Перейменувати «${group.name_uk}»`}
                    >
                        {group.name_uk}
                    </button>
                    <button
                        type="button"
                        onClick={onSelect}
                        aria-pressed={selected}
                        aria-label={`Виділити «${group.name_uk}» у моделі`}
                        className="self-start truncate text-left font-mono text-xs text-ink-muted hover:text-ink"
                    >
                        {group.cad_name || '-'}
                    </button>
                </div>
                <button
                    type="button"
                    onClick={onSelect}
                    tabIndex={-1}
                    aria-hidden="true"
                    className="shrink-0 pt-1 text-sm text-ink-muted tnum"
                >
                    ×{group.count}
                </button>
            </div>

            {(group.mark !== null || group.draft) && !editingGroup && (
                <div className="flex flex-wrap items-center gap-2 pb-2 pl-[76px] pr-2">
                    <MarkChip group={group} />
                    {group.mark === 'unnamed' && (
                        <button
                            type="button"
                            onClick={() => onEdit({ part: group.part, pid: null, focus: 'name' })}
                            className="inline-flex items-center gap-1 text-sm font-semibold text-accent-text hover:underline"
                        >
                            <Pencil size={14} aria-hidden="true" />
                            Назвати
                        </button>
                    )}
                    {group.mark !== null && (
                        <button
                            type="button"
                            onClick={() => onEdit({ part: group.part, pid: null, focus: 'layer' })}
                            className="text-sm font-semibold text-accent-text hover:underline"
                        >
                            Змінити шар
                        </button>
                    )}
                    {group.draft && <DraftChip words={wasWords(group)} />}
                </div>
            )}

            {editingGroup && editing && (
                <div className="px-3 pb-3">
                    <PartEditor
                        key={`${group.part}-group`}
                        group={group}
                        pid={null}
                        focus={editing.focus}
                        context={context}
                        onClose={close}
                    />
                </div>
            )}

            {expanded && (
                <ul className="flex flex-col pb-1 pl-8">
                    {partRows(group).map((row) => {
                        const shown = layerShown && own.get(row.pid) !== 'hidden';
                        const editingPart = editing?.pid === row.pid;
                        return (
                            <li key={row.pid} className="flex flex-col px-2 py-1">
                                <div className="flex items-center gap-1">
                                    <EyeButton
                                        shown={shown}
                                        name={`${row.name_uk}, вузол ${row.pid}`}
                                        onClick={() => onPartEye(row.pid)}
                                    />
                                    <button
                                        type="button"
                                        onClick={() =>
                                            onEdit({
                                                part: group.part,
                                                pid: row.pid,
                                                focus: 'name',
                                            })
                                        }
                                        aria-label={`Перейменувати одну деталь «${row.name_uk}», вузол ${row.pid}`}
                                        className="min-w-0 truncate text-left text-sm text-ink hover:underline"
                                    >
                                        {row.name_uk}
                                    </button>
                                    {row.own && row.layer !== group.layer && (
                                        <span className="truncate text-xs text-ink-muted">
                                            · {row.layer_label}
                                        </span>
                                    )}
                                    <button
                                        type="button"
                                        onClick={onSelect}
                                        aria-label={`Виділити «${group.name_uk}» у моделі`}
                                        className="ml-auto shrink-0 font-mono text-xs text-ink-muted hover:text-ink"
                                    >
                                        вузол {row.pid}
                                    </button>
                                    {row.draft && <DraftChip words={null} />}
                                </div>
                                {editingPart && editing && (
                                    <PartEditor
                                        key={`${group.part}-${row.pid}`}
                                        group={group}
                                        pid={row.pid}
                                        focus={editing.focus}
                                        context={context}
                                        onClose={close}
                                    />
                                )}
                            </li>
                        );
                    })}
                </ul>
            )}
        </li>
    );
}
