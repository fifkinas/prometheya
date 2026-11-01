import { useRef, useState } from 'react';
import { Archive, Plus, Save, Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    directorApi,
    type BatteryCell,
    type BatteryComponentInput,
    type BatteryConfig,
    type BatteryRoleBonusInput,
    type NormCorrection,
    type NormTask,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import {
    Button,
    Collapsible,
    Input,
    LabelPreview,
    Modal,
    Select,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import { MediaPanel } from '@/features/catalog-media/MediaPanel';
import LabelLinesEditor from '@/features/control-panel/sections/widgets/LabelLinesEditor';
import ArticleBuilder, {
    ArticlePartsBadges,
} from '@/features/control-panel/sections/batteries/ArticleBuilder';
import BonusesEditor from '@/features/control-panel/sections/batteries/BonusesEditor';
import { NormHistory, NormSince } from '@/features/control-panel/sections/batteries/NormDates';
import ColorField from '@/features/control-panel/sections/batteries/ColorField';
import ComponentsEditor from '@/features/control-panel/sections/batteries/ComponentsEditor';
import RenameBatteryModal from '@/features/control-panel/sections/batteries/RenameBatteryModal';
import TitleFitNotes from '@/features/control-panel/sections/batteries/TitleFitNotes';
import TitleSettingField from '@/features/control-panel/sections/batteries/TitleSettingField';
import {
    derivedLines,
    nameProblem,
    parse,
    type ArticleParts,
} from '@/features/control-panel/sections/batteries/article';
import {
    draftArticle,
    emptyArticleDraft,
    type ArticleDraft,
} from '@/features/control-panel/sections/batteries/articleDraft';
import { inputFromKopecks } from '@/lib/money';
import {
    buildPayload,
    draftFromCard,
    emptyCardDraft,
    parseCount,
    parseLengthCm,
    parseWeight,
    sameBonuses,
    sameComponents,
    toBonusInputs,
    toComponentInputs,
    type BonusRow,
    type CardDraft,
    type ComponentRow,
} from '@/features/control-panel/sections/batteries/cardDraft';
import { BATTERY_LABEL_SIZES, labelKindOf } from '@/features/staff/batteryLabelSizes';
import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/** The sentinel the unit list carries for «I need one that is not here». */
const ADD_UNIT = '__add__';

/**
 * Where the two writable folds remember whether they are open.
 *
 * Named here rather than inline because a refused sub-resource PUT has to
 * reopen the section it was refused for — see `expandSection` below.
 */
const SECTION_STORAGE = {
    components: 'battery_card_components',
    bonuses: 'battery_card_bonuses',
} as const;

type SectionKey = keyof typeof SECTION_STORAGE;

/** The draft's «діє з» field of each norm («КЯ-18»). */
type NormDateField =
    | 'norm_valid_from'
    | 'norm_weld_valid_from'
    | 'norm_assemble_valid_from'
    | 'norm_test_valid_from';

/** What a save did, when the card itself went through and a sub-resource did not. */
type SaveOutcome = { ok: true } | { ok: false; section: SectionKey; message: string };

/** Everything «Нова ревізія» copies from the card it was pressed on. */
export interface BatteryCardPrefill {
    identity: ArticleDraft;
    card: CardDraft;
    components: ComponentRow[];
    bonuses: BonusRow[];
    /** The card this one is a variant of, so the new one can say where it came from. */
    copiedFrom: string;
}

interface BatteryCardModalProps {
    /** The card being edited, or null for «Нова батарея». */
    card: BatteryConfig | null;
    /** What «Нова ревізія» handed over, or null for a card started from nothing. */
    prefill: BatteryCardPrefill | null;
    /** The whole catalogue: the free revisions and the article collisions are in it. */
    batteries: BatteryConfig[];
    /** The cell directory, retired rows included. */
    cells: BatteryCell[];
    /** `manage_system` — every write behind this modal asks for it. */
    canManage: boolean;
    canViewWarehouse: boolean;
    canManageWarehouse: boolean;
    onClose: () => void;
    /** Swap this modal for another card's — the collision link presses it. */
    onOpenCard: (card: BatteryConfig) => void;
    /** Open «Нова батарея» carrying everything worth copying. */
    onNewRevision: (prefill: BatteryCardPrefill) => void;
    /** Refetch the catalogue: a save, an archive, a delete, an uploaded photo. */
    onChanged: () => void;
    /** Refetch the cell directory after «Інший елемент…» wrote a row. */
    onCellsChanged: () => void;
}

/** The five identity columns of a stored card, or null when it has none. */
function storedParts(card: BatteryConfig): ArticleParts | null {
    const { cells_series, cells_parallel, form_factor, cell_code, revision } = card;
    if (
        cells_series === null ||
        cells_parallel === null ||
        form_factor === null ||
        cell_code === null ||
        revision === null
    ) {
        return null;
    }
    return { cells_series, cells_parallel, form_factor, cell_code, revision };
}

/** «ємність, напругу і струмовіддачу» — as a sentence names a list. */
function listUk(items: string[]): string {
    if (items.length <= 1) return items.join('');
    return `${items.slice(0, -1).join(', ')} і ${items[items.length - 1]}`;
}

/**
 * Why the constructor has no label lines to offer, in the words of the repair.
 *
 * Returns undefined when it has some. The button is shown disabled with this
 * beside it rather than hidden: a director who saw it on one card and not on
 * the next needs to be told which cell is short of which measurement.
 */
function derivedReason(parts: ArticleParts | null, cell: BatteryCell | null): string | undefined {
    if (parts === null || cell === null) {
        return 'Артикул не розібрано на частини — рядки нема з чого порахувати';
    }
    const missing: string[] = [];
    if (cell.capacity_mah === null) missing.push('ємність');
    if (cell.nominal_voltage_mv === null) missing.push('напругу');
    if (cell.max_discharge_ma === null) missing.push('струмовіддачу');
    if (missing.length === 0) return undefined;
    return `Для ${cell.code} у довіднику не вказано ${listUk(missing)} — заповніть їх у розділі «Елементи»`;
}

/**
 * The battery card: what it is called, how it is built and what prints on it.
 *
 * Mounted only while open, so every field is seeded from the row once and one
 * abandoned draft cannot turn up on the next card. The identity is the block
 * that behaves differently between the two doors and is the reason they are one
 * component: on a NEW card it is a builder that spells the article, and on an
 * existing one it is text — the article is immutable, a typo is
 * «Перейменувати» and a variant is «Нова ревізія» (owner decision 1).
 *
 * Three writes, not one (A1). The card is a PUT of the whole card; the bill of
 * material and the premiums are full-replacement PUTs of their own, issued only
 * when what the editor holds differs from what the server last answered. Each
 * refusal is shown in the server's own sentence with its section reopened, and
 * the modal closes only when every write it issued was accepted — invariant 29,
 * a write the server refused is never reported as done.
 */
export default function BatteryCardModal({
    card,
    prefill,
    batteries,
    cells,
    canManage,
    canViewWarehouse,
    canManageWarehouse,
    onClose,
    onOpenCard,
    onNewRevision,
    onChanged,
    onCellsChanged,
}: BatteryCardModalProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [identity, setIdentity] = useState<ArticleDraft>(
        () => prefill?.identity ?? emptyArticleDraft(),
    );
    const [draft, setDraft] = useState<CardDraft>(
        () => (card ? draftFromCard(card) : prefill?.card) ?? emptyCardDraft(),
    );

    // null means «this section has not been edited», which is not the same as
    // «this section is empty»: the rows then come off `/details` and no PUT is
    // issued at all. A prefill starts them non-null, which is what makes the
    // «Нова ревізія» button actually carry the bill of material across.
    const [componentDraft, setComponentDraft] = useState<ComponentRow[] | null>(
        () => prefill?.components ?? null,
    );
    const [bonusDraft, setBonusDraft] = useState<BonusRow[] | null>(() => prefill?.bonuses ?? null);

    // What the server last accepted for the two sub-resources, so a second
    // attempt after one of them was refused does not rewrite the one that went
    // through — and does not write its journal line twice.
    const [writtenComponents, setWrittenComponents] = useState<BatteryComponentInput[] | null>(
        null,
    );
    const [writtenBonuses, setWrittenBonuses] = useState<BatteryRoleBonusInput[] | null>(null);

    // The id of a card created inside this modal. Without it a components PUT
    // refused straight after a successful POST would leave «Зберегти» creating
    // a SECOND card on the next press.
    const [savedId, setSavedId] = useState<number | null>(null);

    const [renameOpen, setRenameOpen] = useState(false);
    const [unitModalOpen, setUnitModalOpen] = useState(false);
    const [newUnit, setNewUnit] = useState('');

    // Bumped to remount the folds, which is how one of them is reopened after
    // the server refused what it held: `Collapsible` keeps its own open state in
    // localStorage and reads it once, in the initialiser.
    const [foldNonce, setFoldNonce] = useState(0);

    const articleFieldRef = useRef<(HTMLInputElement & HTMLSelectElement) | null>(null);

    const cardId = card?.id ?? savedId;

    const detailsQuery = useQuery({
        queryKey: directorKeys.batteryDetails(card?.id ?? 0),
        queryFn: () => directorApi.getBatteryDetails(card?.id ?? 0),
        enabled: card !== null,
    });
    const details = detailsQuery.data;

    // «КЯ-18»: the date each norm runs from, and every row the card had.
    const normsQuery = useQuery({
        queryKey: directorKeys.batteryNorms(card?.id ?? 0),
        queryFn: () => directorApi.getBatteryNorms(card?.id ?? 0),
        enabled: card !== null,
    });
    const normsSince = new Map<NormTask, string | null>(
        (normsQuery.data?.in_force ?? []).map((row) => [row.task, row.valid_from]),
    );
    // «КЯ-18c»: a saved correction a newer dated row ends before today.
    const normCorrections = new Map<NormTask, NormCorrection | null>(
        (normsQuery.data?.in_force ?? []).map((row) => [row.task, row.correction ?? null]),
    );

    const { data: weightUnits = [] } = useQuery({
        queryKey: directorKeys.weightUnits(),
        queryFn: () => directorApi.getWeightUnits(),
    });

    const addUnitMutation = useMutation({
        mutationFn: (code: string) => directorApi.createWeightUnit(code),
        onSuccess: (res) => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.weightUnits() });
            // Chosen straight away: the person opened this box because they
            // needed this unit on the card in front of them.
            setDraft((current) => ({ ...current, weight_unit: res.data.code }));
            setUnitModalOpen(false);
            toast.success(`Одиницю «${res.data.code}» додано`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося додати одиницю', 6000),
    });

    // The card's own unit is kept in the list even if it has since been retired:
    // a dropdown that silently drops the value it is showing would rewrite the
    // card the moment somebody saved an unrelated field.
    const unitOptions = [
        ...weightUnits.map((unit) => ({ value: unit.code, label: unit.code })),
        ...(draft.weight_unit && !weightUnits.some((u) => u.code === draft.weight_unit)
            ? [{ value: draft.weight_unit, label: draft.weight_unit }]
            : []),
        { value: ADD_UNIT, label: 'Інша одиниця…' },
    ];

    // The identity is a builder until the card exists, and text afterwards.
    const built = draftArticle(
        identity,
        cells,
        batteries.map((battery) => battery.name),
    );
    const article = card
        ? {
              name: card.name,
              parts: storedParts(card),
              cell: cells.find((cell) => cell.code === card.cell_code) ?? null,
          }
        : built;

    const serverComponents: BatteryComponentInput[] =
        writtenComponents ??
        details?.components.map((row) => ({
            material_id: row.material_id,
            quantity_per_unit: row.quantity_per_unit,
        })) ??
        [];
    const serverBonuses: BatteryRoleBonusInput[] =
        writtenBonuses ??
        details?.bonuses.map((row) => ({
            specialization_code: row.specialization_code,
            bonus_kopecks: row.bonus_kopecks,
        })) ??
        [];

    const componentRows: ComponentRow[] =
        componentDraft ??
        (details?.components ?? []).map((row) => ({
            material_id: row.material_id,
            quantity: String(row.quantity_per_unit).replace('.', ','),
        }));
    const bonusRows: BonusRow[] =
        bonusDraft ??
        (details?.bonuses ?? []).map((row) => ({
            specialization_code: row.specialization_code,
            amount: inputFromKopecks(row.bonus_kopecks),
        }));

    const componentInputs = toComponentInputs(componentRows);
    const bonusInputs = toBonusInputs(bonusRows);
    const componentsChanged =
        componentDraft !== null && !sameComponents(componentInputs, serverComponents);
    const bonusesChanged = bonusDraft !== null && !sameBonuses(bonusInputs, serverBonuses);

    const editing = card !== null || savedId !== null;
    // The name rule («Ж-1e»): one line, at most 48. Not a label count — how
    // the name lies on the stickers is `TitleFitNotes`, and it refuses nothing.
    const problem = article.name === '' ? null : nameProblem(article.name);
    // Only while the builder is on screen. Once the card exists the article it
    // spells IS that card, and matching it against the catalogue would find the
    // row that was just written and refuse every further save. Ignoring case,
    // as the server compares.
    const clash =
        !editing && built.name
            ? batteries.find((b) => b.name.toLowerCase() === built.name.toLowerCase())
            : undefined;
    const normValue = parseCount(draft.norm);
    // «КЯ-18»: a norm moved when its number differs from the stored one; a
    // new card runs from today and shows no date field.
    const normMoved = (stored: number | null | undefined, typed: string): boolean =>
        card !== null && parseCount(typed) !== (stored ?? null);
    const sinceProps = (
        task: NormTask,
        field: NormDateField,
        typed: string,
        stored: number | null | undefined,
    ) => ({
        task,
        changed: normMoved(stored, typed),
        // null is a row at the floor of the record; undefined, no row at all.
        since: normsSince.has(task) ? (normsSince.get(task) ?? null) : undefined,
        correction: normCorrections.get(task) ?? null,
        value: draft[field],
        onChange: (iso: string) => setDraft((current) => ({ ...current, [field]: iso })),
    });

    /** Reopen a fold the server refused the contents of. */
    const expandSection = (section: SectionKey) => {
        try {
            window.localStorage.setItem(SECTION_STORAGE[section], 'true');
        } catch {
            // Storage blocked (a private window): the toast still names what was
            // refused, and the fold is one click away.
        }
        setFoldNonce((nonce) => nonce + 1);
    };

    const saveMutation = useMutation({
        mutationFn: async (isActive: boolean): Promise<SaveOutcome> => {
            // The parts travel only from the builder: an existing card's
            // are changed by nothing on this form, and a request without
            // them keeps what the card has.
            const payload = buildPayload(
                draft,
                article.name,
                isActive,
                card ? null : article.parts,
            );
            let id = cardId;
            if (id === null) {
                const created = await directorApi.createBattery(payload);
                id = created.data.id;
                setSavedId(id);
            } else {
                await directorApi.updateBattery(id, payload);
            }

            if (componentsChanged) {
                try {
                    await directorApi.replaceBatteryComponents(id, componentInputs);
                    setWrittenComponents(componentInputs);
                } catch (error) {
                    return {
                        ok: false,
                        section: 'components',
                        message:
                            error instanceof Error ? error.message : 'Комплектуючі не збережено',
                    };
                }
            }

            if (bonusesChanged) {
                try {
                    await directorApi.replaceBatteryBonuses(id, bonusInputs);
                    setWrittenBonuses(bonusInputs);
                } catch (error) {
                    return {
                        ok: false,
                        section: 'bonuses',
                        message: error instanceof Error ? error.message : 'Надбавки не збережено',
                    };
                }
            }

            return { ok: true };
        },
        onSuccess: (outcome, isActive) => {
            // The card itself was written either way, so the catalogue behind
            // the modal is stale from this moment on.
            onChanged();
            if (!outcome.ok) {
                expandSection(outcome.section);
                toast.error(outcome.message, 6000);
                return;
            }
            if (!isActive) toast.success('Батарею відправлено в архів');
            onClose();
        },
        // The old handler awaited the response and ignored it entirely: a
        // duplicate name closed the modal and looked like a success.
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти батарею', 6000),
    });

    const deleteMutation = useMutation({
        mutationFn: (id: number) => directorApi.deleteBattery(id),
        onSuccess: (res) => {
            onChanged();
            onClose();
            toast.success(`Батарею «${res.data.name}» видалено`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити', 6000),
    });

    /**
     * Names what goes before it goes: this one cannot be undone from a screen.
     *
     * The numbers are the server's own counts off `/details` (A11) and not a
     * length of something this screen happens to be holding — a confirmation
     * that quotes a figure nobody can check is a confirmation nobody reads
     * twice. Until that answer arrives the sentence simply says less.
     */
    const removeBattery = async () => {
        if (card === null) return;
        const usage = details?.usage;
        const goes = [
            usage?.label_lines ? `рядків великої наклейки: ${usage.label_lines}` : undefined,
            usage?.specs ? `позицій специфікації: ${usage.specs}` : undefined,
        ].filter((part) => part !== undefined);
        // «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a card that
        // recorded output names is retired, never deleted, and the server
        // refuses it. Said here before the dialog, in the server's words, when
        // `/details` already knows; otherwise the server's 409 says it.
        if (usage?.work_log_shifts) {
            toast.error(
                `Є записи історії з батареєю «${card.name}» (змін із виробітком: ${usage.work_log_shifts}): ` +
                    'виведіть її з обігу кнопкою «В архів» замість видалення',
                6000,
            );
            return;
        }

        const yes = await confirm({
            title: `Видалити батарею «${card.name}»?`,
            message:
                `Зникне картка${goes.length ? `, ${goes.join(', ')}` : ''}. ` +
                'Видалити можна лише картку, за якою не записано виробітку. ' +
                'Якщо потрібно лише сховати модель від бригадирів — оберіть «В архів».',
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (yes) deleteMutation.mutate(card.id);
    };

    /** «Зберегти» and «В архів» — one payload, one boolean between them. */
    const attemptSave = (isActive: boolean) => {
        if (problem !== null) {
            articleFieldRef.current?.focus();
            return;
        }
        saveMutation.mutate(isActive);
    };

    const startNewRevision = () => {
        const parts = article.parts;
        if (parts === null) return;
        onNewRevision({
            identity: {
                series: String(parts.cells_series),
                parallel: String(parts.cells_parallel),
                cellCode: parts.cell_code,
                revision: '',
                // Untouched on purpose: the builder then offers the lowest
                // revision this identity has not used, which is the whole
                // reason «Нова ревізія» is one press.
                revisionTouched: false,
                name: '',
                nameTouched: false,
            },
            card: { ...draft, label_lines: draft.label_lines.map((line) => ({ ...line })) },
            components: componentRows.map((row) => ({ ...row })),
            bonuses: bonusRows.map((row) => ({ ...row })),
            copiedFrom: article.name,
        });
    };

    // «Ж-1f»: the card's own layout for its article, as the draft holds it.
    const titleSetting = {
        break: draft.label_title_break,
        font: draft.label_title_font,
    };

    // A name alone draws: the preview is the only box on this screen whose whole
    // job is showing what would come out of the printer at this moment — with
    // the article setting, so a chip click redraws the label before a save.
    const previewRequest = article.name.trim()
        ? {
              kind: 'battery_spec' as const,
              title: article.name.trim(),
              lines: draft.label_lines
                  .filter((line) => line.label.trim())
                  .map((line) => ({ label: line.label.trim(), value: line.value.trim() })),
              titleBreak: draft.label_title_break,
              titleFont: draft.label_title_font,
          }
        : null;

    // Three facts measured against a bench rather than derived from anything:
    // how far the power leads and the balancer lead stick out of the pack, and
    // what strip the cells are welded with.
    const filledBench = [draft.wire_length_cm, draft.balancer_length_cm, draft.weld_strip].filter(
        (value) => value.trim(),
    ).length;

    const filledDescription = [
        draft.display_name,
        draft.modification,
        draft.options,
        draft.geometry,
        draft.cell_layout,
        draft.video_url,
    ].filter((value) => value.trim()).length;

    const reparsable =
        card !== null &&
        article.parts === null &&
        (() => {
            const parts = parse(card.name);
            return parts !== null && cells.some((cell) => cell.code === parts.cell_code);
        })();

    // A stored name the rule refuses cannot be saved at all, and the block
    // above names «Перейменувати». In the builder the same refusal is not a
    // block: the press focuses the field, where the sentence already stands.
    const blocked =
        article.name.trim() === '' ||
        normValue === null ||
        clash !== undefined ||
        (editing && problem !== null);

    return (
        <>
            <Modal
                isOpen
                onClose={onClose}
                title={card ? 'Картка батареї' : 'Нова батарея'}
                size="lg"
                footer={
                    <div className="flex w-full flex-wrap items-center gap-2">
                        {/* Nothing that writes, without the right that writes.
                            The tab opens on `view_all_logs` and every route
                            behind this card asks for `manage_system`, so an
                            ungated «Зберегти» here offered a button the server
                            answers 403 to — after the whole card had been
                            filled in. The sentence beside it names the right,
                            because a screen that is simply missing its buttons
                            reads as broken. */}
                        {canManage ? (
                            <>
                                <Button
                                    variant="success"
                                    size="lg"
                                    className="flex-1"
                                    onClick={() => attemptSave(draft.is_active)}
                                    isLoading={saveMutation.isPending}
                                    disabled={blocked}
                                >
                                    <Save size={16} aria-hidden="true" />
                                    Зберегти
                                </Button>
                                {/* «Или удалить полностью, или поместить в архив» — the
                                    owner's own two options, side by side, at the place
                                    somebody looks for a delete. The archive is the same
                                    `is_active` switch below; this is the shortcut, and
                                    the destructive one asks first. */}
                                {card !== null && draft.is_active && (
                                    <Button
                                        variant="secondary"
                                        size="lg"
                                        onClick={() => attemptSave(false)}
                                        isLoading={saveMutation.isPending}
                                        disabled={blocked}
                                    >
                                        <Archive size={16} aria-hidden="true" />В архів
                                    </Button>
                                )}
                                {card !== null && (
                                    <Button
                                        variant="danger"
                                        size="lg"
                                        onClick={() => void removeBattery()}
                                        isLoading={deleteMutation.isPending}
                                    >
                                        <Trash2 size={16} aria-hidden="true" />
                                        Видалити
                                    </Button>
                                )}
                            </>
                        ) : (
                            <span className="text-sm text-ink-muted">
                                Перегляд без змін — редагування картки відкриває право «Керування
                                системою»
                            </span>
                        )}
                    </div>
                }
            >
                <div className="grid grid-cols-1 gap-5 md:grid-cols-[1fr_260px]">
                    {/* Identity first, because it is what the card IS. */}
                    <div className="flex min-w-0 flex-col gap-3">
                        {editing ? (
                            <>
                                <span className="text-lg font-semibold text-ink">
                                    {article.name}
                                </span>
                                {article.parts ? (
                                    <ArticlePartsBadges parts={article.parts} />
                                ) : (
                                    <span className="text-sm text-warning">
                                        Частини не задано
                                        {reparsable &&
                                            ' — наступне збереження розбере артикул на частини'}
                                    </span>
                                )}
                                {card?.by_scheme === false && (
                                    <span className="text-sm text-ink-muted">
                                        Не за схемою — дозволено
                                    </span>
                                )}
                                {problem ? (
                                    <span className="text-sm font-semibold text-danger">
                                        {problem}. Виправте через «Перейменувати»
                                    </span>
                                ) : (
                                    <TitleFitNotes name={article.name} setting={titleSetting} />
                                )}
                                {details?.renames.map((rename) => (
                                    <span
                                        key={`${rename.old_name}-${rename.renamed_at}`}
                                        className="text-sm text-ink-muted"
                                    >
                                        Раніше: {rename.old_name} (
                                        {formatFullDate(rename.renamed_at.slice(0, 10))})
                                    </span>
                                ))}
                                {card !== null && (
                                    <div className="flex flex-wrap gap-2">
                                        {/* It opens a CREATE form, so it asks
                                            for the right that creates. */}
                                        {canManage && article.parts && (
                                            <Button
                                                variant="secondary"
                                                size="sm"
                                                type="button"
                                                onClick={startNewRevision}
                                            >
                                                Нова ревізія
                                            </Button>
                                        )}
                                        {canManage && (
                                            <Button
                                                variant="secondary"
                                                size="sm"
                                                type="button"
                                                onClick={() => setRenameOpen(true)}
                                            >
                                                Перейменувати…
                                            </Button>
                                        )}
                                    </div>
                                )}
                            </>
                        ) : (
                            <>
                                {prefill && (
                                    <span className="text-sm text-ink-muted">
                                        Скопійовано з «{prefill.copiedFrom}»
                                    </span>
                                )}
                                <ArticleBuilder
                                    batteries={batteries}
                                    cells={cells}
                                    draft={identity}
                                    onChange={setIdentity}
                                    canType={canManage}
                                    onCellsChanged={onCellsChanged}
                                    onOpenExisting={onOpenCard}
                                    fieldRef={articleFieldRef}
                                />
                            </>
                        )}
                    </div>

                    {/* The preview, and the two files that hang off the card. */}
                    <div className="flex min-w-0 flex-col gap-5 md:col-start-2 md:row-span-2 md:self-start md:sticky md:top-0">
                        <LabelPreview
                            request={previewRequest}
                            placeholder="Оберіть елемент — і артикул складеться сам"
                            caption="Малюється тим самим кодом, що й наклейка на принтері."
                        />
                        {article.name.trim() && !problem && (
                            <TitleSettingField
                                name={article.name.trim()}
                                value={titleSetting}
                                canManage={canManage}
                                onChange={(next) =>
                                    setDraft((current) => ({
                                        ...current,
                                        label_title_break: next.break,
                                        label_title_font: next.font,
                                    }))
                                }
                            />
                        )}
                        {/* Edit mode only: a card being created has no id yet,
                            and an upload needs somewhere to go. */}
                        {card !== null && (
                            <MediaPanel
                                ownerKind="battery"
                                ownerId={card.id}
                                label={card.name}
                                media={card.media ?? null}
                                canManage={canManage}
                                onChanged={onChanged}
                            />
                        )}
                        {card !== null && <ColorField card={card} canManage={canManage} />}
                    </div>

                    <div className="flex min-w-0 flex-col gap-4 md:col-start-1">
                        <div className="flex flex-col gap-3 sm:flex-row">
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Норма паяння (шт/зміну)"
                                    type="tel"
                                    inputMode="numeric"
                                    value={draft.norm}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            norm: e.target.value.replace(/\D/g, ''),
                                        })
                                    }
                                    error={
                                        normValue === null
                                            ? 'Вкажіть норму — більше за нуль'
                                            : undefined
                                    }
                                />
                                <NormSince
                                    {...sinceProps(
                                        'soldering',
                                        'norm_valid_from',
                                        draft.norm,
                                        card?.norm,
                                    )}
                                />
                            </div>
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Норма зварювання (шт/зміну)"
                                    type="tel"
                                    inputMode="numeric"
                                    value={draft.norm_weld}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            norm_weld: e.target.value.replace(/\D/g, ''),
                                        })
                                    }
                                    hint="Можна лишити порожнім — тоді «не задана»"
                                />
                                <NormSince
                                    {...sinceProps(
                                        'welding',
                                        'norm_weld_valid_from',
                                        draft.norm_weld,
                                        card?.norm_weld,
                                    )}
                                />
                            </div>
                        </div>

                        {/* «У-5a»: every scanning stage has a norm to count
                            down — the assembler and the tester too. Empty is
                            «не задана», and then no clock is drawn. */}
                        <div className="flex flex-col gap-3 sm:flex-row">
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Норма збирання (шт/зміну)"
                                    type="tel"
                                    inputMode="numeric"
                                    value={draft.norm_assemble}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            norm_assemble: e.target.value.replace(/\D/g, ''),
                                        })
                                    }
                                    hint="Можна лишити порожнім — тоді «не задана»"
                                />
                                <NormSince
                                    {...sinceProps(
                                        'assembly',
                                        'norm_assemble_valid_from',
                                        draft.norm_assemble,
                                        card?.norm_assemble,
                                    )}
                                />
                            </div>
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Норма ВТК (шт/зміну)"
                                    type="tel"
                                    inputMode="numeric"
                                    value={draft.norm_test}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            norm_test: e.target.value.replace(/\D/g, ''),
                                        })
                                    }
                                    hint="Можна лишити порожнім — тоді «не задана»"
                                />
                                <NormSince
                                    {...sinceProps(
                                        'testing',
                                        'norm_test_valid_from',
                                        draft.norm_test,
                                        card?.norm_test,
                                    )}
                                />
                            </div>
                        </div>

                        {normsQuery.data && <NormHistory history={normsQuery.data.history} />}

                        {/* Three weights, one unit. Three unit selectors on one
                            card invite «1,95 кг» beside «2100 г» on the same
                            sticker, which is the «кг кг» defect again in a shape
                            where every individual field looks right. */}
                        <div className="flex flex-col gap-3 sm:flex-row">
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Вага нетто"
                                    type="tel"
                                    inputMode="decimal"
                                    value={draft.weight}
                                    onChange={(e) =>
                                        setDraft({ ...draft, weight: parseWeight(e.target.value) })
                                    }
                                    hint="Друкується на наклейці"
                                />
                            </div>
                            <div className="min-w-0 sm:flex-1">
                                <Select
                                    label="Одиниця"
                                    value={draft.weight_unit}
                                    options={unitOptions}
                                    onChange={(e) => {
                                        const chosen = e.target.value;
                                        if (chosen === ADD_UNIT) {
                                            setNewUnit('');
                                            setUnitModalOpen(true);
                                            return;
                                        }
                                        setDraft({ ...draft, weight_unit: chosen });
                                    }}
                                    hint="Спільна для всіх трьох ваг"
                                />
                            </div>
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Вага брутто"
                                    type="tel"
                                    inputMode="decimal"
                                    value={draft.weight_gross}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            weight_gross: parseWeight(e.target.value),
                                        })
                                    }
                                />
                            </div>
                            <div className="min-w-0 sm:flex-1">
                                <Input
                                    label="Вага коробки"
                                    type="tel"
                                    inputMode="decimal"
                                    value={draft.weight_box}
                                    onChange={(e) =>
                                        setDraft({
                                            ...draft,
                                            weight_box: parseWeight(e.target.value),
                                        })
                                    }
                                />
                            </div>
                        </div>

                        <Input
                            label="Скільки вміщується в коробку"
                            type="tel"
                            inputMode="numeric"
                            value={draft.units_per_box}
                            onChange={(e) =>
                                setDraft({
                                    ...draft,
                                    units_per_box: e.target.value.replace(/\D/g, ''),
                                })
                            }
                            hint="Можна лишити порожнім — тоді форма друку запитає"
                        />

                        <Collapsible
                            key={`components-${foldNonce}`}
                            storageKey={SECTION_STORAGE.components}
                            title="Комплектуючі"
                            badge={
                                <span className="text-sm text-ink-muted">
                                    · {componentInputs.length || 'не вказано'}
                                </span>
                            }
                        >
                            <ComponentsEditor
                                rows={componentRows}
                                onChange={setComponentDraft}
                                canViewWarehouse={canViewWarehouse}
                                canManageWarehouse={canManageWarehouse}
                            />
                        </Collapsible>

                        <Collapsible
                            key={`bonuses-${foldNonce}`}
                            storageKey={SECTION_STORAGE.bonuses}
                            title="Надбавки за понаднорму"
                            badge={
                                <span className="text-sm text-ink-muted">
                                    ·{' '}
                                    {bonusInputs.length
                                        ? `${bonusInputs.length} ${plural(bonusInputs.length, 'посада', 'посади', 'посад')}`
                                        : 'не вказано'}
                                </span>
                            }
                        >
                            <BonusesEditor rows={bonusRows} onChange={setBonusDraft} />
                        </Collapsible>

                        <Collapsible
                            key={`description-${foldNonce}`}
                            storageKey="battery_card_description"
                            title="Опис із довідника"
                            badge={
                                <span className="text-sm text-ink-muted">
                                    ·{' '}
                                    {filledDescription
                                        ? `${filledDescription} з 6`
                                        : 'не заповнено'}
                                </span>
                            }
                        >
                            <div className="flex flex-col gap-3">
                                <Input
                                    label="Назва для каталогу"
                                    inputSize="sm"
                                    maxLength={120}
                                    value={draft.display_name}
                                    onChange={(e) =>
                                        setDraft({ ...draft, display_name: e.target.value })
                                    }
                                />
                                <Input
                                    label="Модифікація"
                                    inputSize="sm"
                                    maxLength={120}
                                    value={draft.modification}
                                    onChange={(e) =>
                                        setDraft({ ...draft, modification: e.target.value })
                                    }
                                />
                                <Input
                                    label="Опції"
                                    inputSize="sm"
                                    maxLength={200}
                                    value={draft.options}
                                    onChange={(e) =>
                                        setDraft({ ...draft, options: e.target.value })
                                    }
                                />
                                <Input
                                    label="Геометрія"
                                    inputSize="sm"
                                    maxLength={120}
                                    value={draft.geometry}
                                    onChange={(e) =>
                                        setDraft({ ...draft, geometry: e.target.value })
                                    }
                                />
                                <Input
                                    label="Розкладка елементів"
                                    inputSize="sm"
                                    maxLength={120}
                                    value={draft.cell_layout}
                                    onChange={(e) =>
                                        setDraft({ ...draft, cell_layout: e.target.value })
                                    }
                                />
                                <Input
                                    label="Посилання на відео"
                                    inputSize="sm"
                                    type="url"
                                    maxLength={500}
                                    value={draft.video_url}
                                    onChange={(e) =>
                                        setDraft({ ...draft, video_url: e.target.value })
                                    }
                                />
                            </div>
                        </Collapsible>

                        <Collapsible
                            key={`bench-${foldNonce}`}
                            storageKey="battery_card_bench"
                            title="Заміри пакета"
                            badge={
                                <span className="text-sm text-ink-muted">
                                    · {filledBench ? `${filledBench} з 3` : 'не заміряно'}
                                </span>
                            }
                        >
                            <div className="flex flex-col gap-3">
                                <div className="grid grid-cols-2 gap-3">
                                    <Input
                                        label="Довжина силового проводу, см"
                                        inputSize="sm"
                                        inputMode="decimal"
                                        value={draft.wire_length_cm}
                                        onChange={(e) =>
                                            setDraft({
                                                ...draft,
                                                wire_length_cm: parseLengthCm(e.target.value),
                                            })
                                        }
                                    />
                                    <Input
                                        label="Довжина балансира, см"
                                        inputSize="sm"
                                        inputMode="decimal"
                                        value={draft.balancer_length_cm}
                                        onChange={(e) =>
                                            setDraft({
                                                ...draft,
                                                balancer_length_cm: parseLengthCm(e.target.value),
                                            })
                                        }
                                    />
                                </div>
                                <Input
                                    label="Стрічка для зварювання"
                                    inputSize="sm"
                                    maxLength={120}
                                    placeholder="Никелированная, 0.20x10 2 слоя"
                                    value={draft.weld_strip}
                                    onChange={(e) =>
                                        setDraft({ ...draft, weld_strip: e.target.value })
                                    }
                                />
                            </div>
                        </Collapsible>

                        {/* «Р-19»: the print screen's «Батареї» tab
                            preselects this size for the card. Empty is a real
                            answer — the tab then asks — so it is an option,
                            not a placeholder. */}
                        <Select
                            label="Наклейка"
                            value={draft.preferred_label_kind ?? ''}
                            onChange={(e) =>
                                setDraft({
                                    ...draft,
                                    preferred_label_kind: labelKindOf(e.target.value),
                                })
                            }
                            options={[
                                { value: '', label: 'Не задано — обирати при друку' },
                                ...BATTERY_LABEL_SIZES.map((size) => ({
                                    value: size.kind,
                                    label: `${size.label} — ${size.carries}`,
                                })),
                            ]}
                            hint="Цей розмір вкладка «Друк → Батареї» пропонує першим"
                        />

                        <LabelLinesEditor
                            lines={draft.label_lines}
                            onChange={(label_lines) => setDraft({ ...draft, label_lines })}
                            derived={derivedLines(article.parts, article.cell)}
                            derivedDisabledReason={derivedReason(article.parts, article.cell)}
                        />

                        <Switch
                            checked={draft.is_active}
                            onChange={(checked) => setDraft({ ...draft, is_active: checked })}
                            label="Відображати у Бригадирів"
                        />
                    </div>
                </div>
            </Modal>

            <Modal
                isOpen={unitModalOpen}
                onClose={() => setUnitModalOpen(false)}
                title="Нова одиниця виміру"
                footer={
                    <Button
                        variant="primary"
                        size="lg"
                        onClick={() => addUnitMutation.mutate(newUnit.trim())}
                        isLoading={addUnitMutation.isPending}
                        disabled={!newUnit.trim()}
                    >
                        <Plus size={16} aria-hidden="true" />
                        Додати
                    </Button>
                }
            >
                <Input
                    label="Як вона друкується на наклейці"
                    value={newUnit}
                    // No spaces: the unit is written straight into an EZPL field,
                    // where a space is a separator and not a character.
                    onChange={(e) => setNewUnit(e.target.value.replace(/\s/g, ''))}
                    hint="Наприклад «т» або «фунт». До 12 символів, без пробілів"
                    maxLength={12}
                />
            </Modal>

            {renameOpen && card !== null && (
                <RenameBatteryModal
                    battery={card}
                    usage={details?.usage ?? null}
                    cells={cells}
                    onClose={() => setRenameOpen(false)}
                    onRenamed={() => {
                        setRenameOpen(false);
                        onChanged();
                        // The article IS the card's identity, so the card on
                        // screen is no longer the card in the database. Closing
                        // is the honest answer; the grid behind reopens it.
                        onClose();
                    }}
                />
            )}
        </>
    );
}
