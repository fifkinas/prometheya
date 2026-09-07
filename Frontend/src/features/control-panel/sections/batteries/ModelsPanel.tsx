import { useState } from 'react';
import { Archive, BatteryCharging, Plus, Save, Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    directorApi,
    type BatteryCell,
    type BatteryConfig,
    type BatteryConfigPayload,
} from '@/api/director.api';
import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    LabelPreview,
    Modal,
    Select,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import { directorKeys, foremanKeys } from '@/api/queryKeys';
import LabelLinesEditor from '@/features/control-panel/sections/widgets/LabelLinesEditor';

/** What the plant weighs batteries in, and what an empty card starts on. */
const DEFAULT_UNIT = 'кг';

/** The sentinel the unit list carries for «I need one that is not here». */
const ADD_UNIT = '__add__';

interface ModelsPanelProps {
    /** The catalogue, fetched by the host so the section strip can count it. */
    batteries: BatteryConfig[];
    isLoading: boolean;
    /**
     * The cell directory, read only to name the maker of a card's cell.
     *
     * The catalogue row carries `cell_code` and nothing about whose cell it is
     * — the maker lives on the `battery_cells` row, one join away — so the card
     * looks it up here instead of the list carrying a denormalised copy that
     * would go stale the moment the directory is corrected.
     */
    cells: BatteryCell[];
}

/**
 * Keep the digits and at most one decimal comma, drop everything else.
 *
 * The hard limiter the owner asked for on 04.09.2026, after the plant's
 * stickers spent a month reading «Вага: 1,95 кг кг»: the unit was typed into
 * this field and the sticker appends its own. Typing «кг» here now simply does
 * not appear — there is nowhere for it to land, and the selector beside the
 * field is where it goes. A dot becomes the comma the sticker prints, so two
 * cards cannot end up writing the same quantity two ways.
 */
const parseWeight = (raw: string): string => {
    const [whole = '', ...fraction] = raw
        .replace(/[^\d.,]/g, '')
        .replace(/\./g, ',')
        .split(',');
    if (!fraction.length) return whole;
    return `${whole},${fraction.join('').slice(0, 3)}`;
};

/** A blank battery, pre-filled with the prefix every model here starts with. */
const emptyDraft = (): BatteryConfigPayload & { id: number | null } => ({
    id: null,
    name: 'PRO-',
    norm: 1,
    weight: '',
    weight_unit: DEFAULT_UNIT,
    is_active: true,
    units_per_box: null,
    label_lines: [],
});

/** «9» becomes 9, and an emptied field becomes «нікому не відомо», not zero. */
const parseBoxCount = (raw: string): number | null => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return null;
    return Math.max(1, parseInt(digits, 10));
};

/**
 * «Моделі» — the battery catalogue, as a grid of cards over one editor.
 *
 * Lifted out of `BatteriesTab` unchanged when that file became the host of two
 * sections. What is new here is one line on the card: the maker of the cell the
 * article names, looked up in the directory the sibling section maintains.
 */
export default function ModelsPanel({ batteries, isLoading, cells }: ModelsPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editData, setEditData] = useState(emptyDraft());
    const [unitModalOpen, setUnitModalOpen] = useState(false);
    const [newUnit, setNewUnit] = useState('');

    const { data: weightUnits = [] } = useQuery({
        queryKey: directorKeys.weightUnits(),
        queryFn: () => directorApi.getWeightUnits(),
    });

    // The card's own unit is kept in the list even if it has since been
    // retired: a dropdown that silently drops the value it is showing would
    // rewrite the card the moment somebody saved an unrelated field.
    const unitOptions = [
        ...weightUnits.map((unit) => ({ value: unit.code, label: unit.code })),
        ...(editData.weight_unit && !weightUnits.some((u) => u.code === editData.weight_unit)
            ? [{ value: editData.weight_unit, label: editData.weight_unit }]
            : []),
        { value: ADD_UNIT, label: 'Інша одиниця…' },
    ];

    const addUnitMutation = useMutation({
        mutationFn: (code: string) => directorApi.createWeightUnit(code),
        onSuccess: (res) => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.weightUnits() });
            // Chosen straight away: the person opened this box because they
            // needed this unit on the card in front of them.
            setEditData((current) => ({ ...current, weight_unit: res.data.code }));
            setUnitModalOpen(false);
            toast.success(`Одиницю «${res.data.code}» додано`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося додати одиницю', 6000),
    });

    const invalidateBatteries = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.batteries() });
        // Foremen pick from this list, so their cached copy is stale now too.
        void queryClient.invalidateQueries({ queryKey: foremanKeys.activeBatteries() });
    };

    const saveMutation = useMutation({
        mutationFn: () => {
            const payload: BatteryConfigPayload = {
                name: editData.name,
                norm: editData.norm,
                weight: editData.weight || null,
                // Cleared together: a unit with no number is a leftover the
                // next person to fill the weight in would silently inherit.
                weight_unit: editData.weight ? editData.weight_unit : null,
                is_active: editData.is_active,
                units_per_box: editData.units_per_box,
                // A line with no wording is a row somebody added and left
                // blank; it would print as «: значення». The value may be
                // empty — that is how a line is switched off.
                label_lines: editData.label_lines.filter((line) => line.label.trim()),
            };
            return editData.id
                ? directorApi.updateBattery(editData.id, payload)
                : directorApi.createBattery(payload);
        },
        onSuccess: () => {
            setModalOpen(false);
            invalidateBatteries();
        },
        // The old handler awaited the response and ignored it entirely: a
        // duplicate name closed the modal and looked like a success.
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти батарею', 6000),
    });

    // «В архів» writes the card back with the switch off, so it is one code
    // path with the switch above rather than a second way to mean the same
    // thing. The model stays, its label lines stay, foremen stop seeing it.
    const archiveMutation = useMutation({
        mutationFn: (id: number) =>
            directorApi.updateBattery(id, {
                name: editData.name,
                norm: editData.norm,
                weight: editData.weight || null,
                weight_unit: editData.weight ? editData.weight_unit : null,
                is_active: false,
                units_per_box: editData.units_per_box,
                label_lines: editData.label_lines.filter((line) => line.label.trim()),
            }),
        onSuccess: () => {
            setModalOpen(false);
            invalidateBatteries();
            toast.success('Батарею відправлено в архів');
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося відправити в архів', 6000),
    });

    const deleteMutation = useMutation({
        mutationFn: (id: number) => directorApi.deleteBattery(id),
        onSuccess: (res) => {
            setModalOpen(false);
            invalidateBatteries();
            toast.success(`Батарею «${res.data.name}» видалено`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося видалити', 6000),
    });

    /** Names what goes before it goes: this one cannot be undone from a screen. */
    const removeBattery = async () => {
        if (editData.id === null) return;
        const lines = editData.label_lines.filter((line) => line.label.trim()).length;
        const yes = await confirm({
            title: `Видалити батарею «${editData.name}»?`,
            message:
                `Зникне картка${lines ? `, рядків великої наклейки: ${lines}` : ''} ` +
                'і складська специфікація цієї батареї. ' +
                'Виробіток за минулі зміни залишиться — у змінах зберігається назва. ' +
                'Якщо потрібно лише сховати модель від бригадирів — оберіть «В архів».',
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (yes) deleteMutation.mutate(editData.id);
    };

    const openEdit = (battery: BatteryConfig) => {
        setEditData({
            ...battery,
            weight: battery.weight ?? '',
            // A card written before the unit column carries none. «кг» is what
            // its sticker has been printing all along, so that is what the
            // field shows rather than an empty box the director must guess at.
            weight_unit: battery.weight_unit ?? DEFAULT_UNIT,
            // Copied, not aliased: the editor mutates this list on every
            // keystroke, and the cached query result must not move under it.
            label_lines: battery.label_lines.map((line) => ({ ...line })),
        });
        setModalOpen(true);
    };

    // A name is the whole requirement. It used to also demand a filled-in
    // value on some line, so a card with its name already typed in still read
    // «Заповніть назву і хоча б один рядок» — «тут ничего не рисуется»
    // (owner, 20.08.2026). A title-only label draws perfectly well, and it is
    // what would come out of the printer at that moment, which is the only
    // thing this box is for. Empty values still do not print: that is the
    // «з елементами / без елементів» switch, not an unfinished card.
    const previewRequest = editData.name.trim()
        ? {
              kind: 'battery_spec' as const,
              title: editData.name.trim(),
              lines: editData.label_lines
                  .filter((line) => line.label.trim())
                  .map((line) => ({ label: line.label.trim(), value: line.value.trim() })),
          }
        : null;

    // Narrowed once, so the two buttons below need no assertion: a card being
    // created has nothing to archive and nothing to delete.
    const editingId = editData.id;

    return (
        <div className="animate-fade-in">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <h2 className="m-0 text-xl font-semibold tracking-tight text-accent-text">
                    База батарей
                </h2>
                <Button
                    variant="success"
                    size="sm"
                    onClick={() => {
                        setEditData(emptyDraft());
                        setModalOpen(true);
                    }}
                >
                    <Plus size={16} aria-hidden="true" />
                    Нова батарея
                </Button>
            </div>

            {/* On a fresh install this screen was a heading and nothing else —
                no spinner while the list loaded, no word about what to do once
                it came back empty. */}
            {isLoading && <Skeleton lines={3} className="h-[110px]" />}

            {!isLoading && batteries.length === 0 && (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="Батарей ще немає"
                    description="Додайте першу модель — бригадири обиратимуть її у виробітку."
                />
            )}

            {/* No scrollbar-hide here. The class removes the scrollbar
                outright, so a list capped at 65vh looked like the whole
                list — «простір виділяється, а карток не видно» (owner
                report, 19.08.2026). The count above says how many there
                are; the scrollbar says there are more below. */}
            <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                {batteries.map((b) => {
                    // Nothing invented when the card names no cell, or names one
                    // the directory has not heard of: the line is simply absent.
                    // A card with five NULL parts is the ordinary state of one
                    // named by hand, not a load that failed.
                    const maker = cells.find((cell) => cell.code === b.cell_code)?.manufacturer;
                    return (
                        // A real <button>, not a <div onClick>: the card opens the
                        // editor, so it has to be reachable with Tab and activated
                        // with Enter -- previously that was possible with a mouse only.
                        <button
                            key={b.id}
                            type="button"
                            onClick={() => openEdit(b)}
                            className={`min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${b.is_active ? 'opacity-100' : 'opacity-50'}`}
                        >
                            <Card
                                interactive
                                surface="raised"
                                padding="sm"
                                className="flex h-full min-h-[110px] min-w-0 flex-col overflow-hidden"
                            >
                                <span className="w-full truncate text-base font-semibold leading-tight text-ink">
                                    {b.name}
                                </span>
                                <span className="mt-auto flex w-full min-w-0 flex-col items-start gap-2 overflow-hidden pt-3">
                                    <span className="truncate overline">
                                        Норма: <b className="text-accent-text">{b.norm} шт.</b>
                                    </span>
                                    {maker && (
                                        <span className="w-full truncate text-sm text-ink-muted">
                                            {maker}
                                        </span>
                                    )}
                                    <Badge tone={b.is_active ? 'success' : 'danger'} size="sm">
                                        {b.is_active ? 'Активна' : 'Архів'}
                                    </Badge>
                                </span>
                            </Card>
                        </button>
                    );
                })}
            </div>

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editData.id ? 'Редагувати батарею' : 'Створити батарею'}
                size="lg"
                footer={
                    <div className="flex w-full flex-wrap items-center gap-2">
                        <Button
                            variant="success"
                            size="lg"
                            className="flex-1"
                            onClick={() => saveMutation.mutate()}
                            isLoading={saveMutation.isPending}
                            disabled={!editData.name.trim()}
                        >
                            <Save size={16} aria-hidden="true" />
                            Зберегти
                        </Button>
                        {/* «Или удалить полностью, или поместить в архив» —
                            the owner's own two options, side by side, at the
                            place somebody looks for a delete. The archive is
                            the same `is_active` switch above; this is the
                            shortcut, and the destructive one asks first. */}
                        {editingId !== null && editData.is_active && (
                            <Button
                                variant="secondary"
                                size="lg"
                                onClick={() => archiveMutation.mutate(editingId)}
                                isLoading={archiveMutation.isPending}
                            >
                                <Archive size={16} aria-hidden="true" />В архів
                            </Button>
                        )}
                        {editingId !== null && (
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
                    </div>
                }
            >
                <div className="grid grid-cols-1 gap-5 md:grid-cols-[1fr_260px]">
                    <div className="flex min-w-0 flex-col gap-4">
                        <Input
                            label="Назва (PRO-6S3P…)"
                            value={editData.name}
                            onChange={(e) => setEditData({ ...editData, name: e.target.value })}
                        />

                        <div className="flex gap-3">
                            <Input
                                label="Норма (шт)"
                                type="number"
                                value={editData.norm}
                                onChange={(e) =>
                                    setEditData({ ...editData, norm: Number(e.target.value) })
                                }
                            />
                            <Input
                                label="Вага (необов'язково)"
                                type="tel"
                                inputMode="decimal"
                                value={editData.weight ?? ''}
                                onChange={(e) =>
                                    setEditData({
                                        ...editData,
                                        weight: parseWeight(e.target.value),
                                    })
                                }
                                hint="Тільки число"
                            />
                            <Select
                                label="Одиниця"
                                value={editData.weight_unit ?? DEFAULT_UNIT}
                                options={unitOptions}
                                onChange={(e) => {
                                    const chosen = e.target.value;
                                    if (chosen === ADD_UNIT) {
                                        setNewUnit('');
                                        setUnitModalOpen(true);
                                        return;
                                    }
                                    setEditData({ ...editData, weight_unit: chosen });
                                }}
                            />
                        </div>

                        <Input
                            label="Скільки вміщується в коробку"
                            type="tel"
                            inputMode="numeric"
                            value={editData.units_per_box ?? ''}
                            onChange={(e) =>
                                setEditData({
                                    ...editData,
                                    units_per_box: parseBoxCount(e.target.value),
                                })
                            }
                            hint="Можна лишити порожнім — тоді форма друку запитає"
                        />

                        <LabelLinesEditor
                            lines={editData.label_lines}
                            onChange={(label_lines) => setEditData({ ...editData, label_lines })}
                        />

                        <Switch
                            checked={editData.is_active}
                            onChange={(checked) => setEditData({ ...editData, is_active: checked })}
                            label="Відображати у Бригадирів"
                        />
                    </div>

                    <div className="md:sticky md:top-0 md:self-start">
                        <LabelPreview
                            request={previewRequest}
                            placeholder="Вкажіть назву батареї"
                            caption="Малюється тим самим кодом, що й наклейка на принтері."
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
                    // No spaces: the unit is written straight into an EZPL
                    // field, where a space is a separator and not a character.
                    onChange={(e) => setNewUnit(e.target.value.replace(/\s/g, ''))}
                    hint="Наприклад «т» або «фунт». До 12 символів, без пробілів"
                    maxLength={12}
                />
            </Modal>
        </div>
    );
}
