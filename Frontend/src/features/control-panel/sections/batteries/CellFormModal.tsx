import { useState } from 'react';
import { Plus, Save } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type BatteryCell, type BatteryCellPayload } from '@/api/director.api';
import { Button, Input, Modal, Select, useToast } from '@/components/ui';
import { MediaPanel } from '@/features/catalog-media/MediaPanel';
import { directorKeys } from '@/api/queryKeys';

interface CellFormModalProps {
    /** The row being edited, or null for «Новий елемент». */
    cell: BatteryCell | null;
    /**
     * What a NEW row starts on, when the caller already knows part of it.
     *
     * The battery card opens this form from two places that both know which
     * element they are adding: «Додати елемент P42A» beside an article somebody
     * typed, whose code and form factor are inside that article. Retyping what
     * is already on screen is how the two come to disagree by one character —
     * and one cell code spelled two ways is two products in every report.
     * Ignored when `cell` is given: an existing row's code is immutable.
     */
    prefill?: { code: string; form_factor: string };
    onClose: () => void;
    /**
     * Called with the row the server wrote, so the caller refetches — and, where
     * it opened this form to fill a field of its own, selects it straight away.
     */
    onSaved: (cell: BatteryCell) => void;
}

/** The manufacturer slot's two answers that are not a maker in the dictionary. */
const NO_MAKER = '';
const ADD_MAKER = '__add__';

/** «Матеріал складу» left empty: the cell is bought onto no shelf. */
const NO_MATERIAL = '';

/**
 * The character class both the cell code and the form factor are held to.
 *
 * The same one the article grammar spells them with — `[A-Z0-9]` in
 * `batteries/article.ts`, `ck_battery_cells_code` and
 * `ck_battery_cells_form_factor` — applied while the director types instead of
 * after they press save. A lowercase «eve50e» is refused by the server in its
 * own sentence; uppercasing it here means that sentence is never needed.
 */
const upperCode = (raw: string): string => raw.toUpperCase().replace(/[^A-Z0-9]/g, '');

/** A measured value is a whole number of its unit, or nothing at all. */
const digitsOnly = (raw: string): string => raw.replace(/\D/g, '');

/** «5000» becomes 5000, and an emptied field becomes «не виміряно», not zero. */
const toCount = (raw: string): number | null => (raw ? parseInt(raw, 10) : null);

/** One typed line, or null — the shape `_text()` on the server reads. */
const orNull = (raw: string): string | null => raw.trim() || null;

interface CellForm {
    code: string;
    manufacturer_code: string;
    model: string;
    form_factor: string;
    chemistry: string;
    capacity_mah: string;
    nominal_voltage_mv: string;
    max_discharge_ma: string;
    datasheet_url: string;
    /** A `materials.id` as text, or `NO_MATERIAL`. */
    material_id: string;
}

/** A measured value as the field shows it, and an empty box for «не вказано». */
const numberText = (value: number | null | undefined): string =>
    value === null || value === undefined ? '' : String(value);

/** The three numbers carried as typed text, so a half-typed one is never NaN. */
const draftOf = (
    cell: BatteryCell | null,
    prefill?: { code: string; form_factor: string },
): CellForm => ({
    code: cell?.code ?? prefill?.code ?? '',
    manufacturer_code: cell?.manufacturer_code ?? NO_MAKER,
    model: cell?.model ?? '',
    form_factor: cell?.form_factor ?? prefill?.form_factor ?? '',
    chemistry: cell?.chemistry ?? '',
    capacity_mah: numberText(cell?.capacity_mah),
    nominal_voltage_mv: numberText(cell?.nominal_voltage_mv),
    max_discharge_ma: numberText(cell?.max_discharge_ma),
    datasheet_url: cell?.datasheet_url ?? '',
    material_id:
        cell?.material_id === null || cell?.material_id === undefined
            ? NO_MATERIAL
            : String(cell.material_id),
});

/**
 * «Новий елемент» and «Змінити» — one form for both doors of the cell directory.
 *
 * The code is the field that behaves differently between them, and it is the
 * reason the two are one component rather than two: on an existing row it is
 * shown and not edited, because it is spelled into the article of every card
 * built on this cell, and the server refuses a changed one rather than ignoring
 * it. Everything else — the maker, the form factor, the three electrical values
 * — may be corrected at any time and reaches no card's name.
 *
 * Mounted only while open (the caller renders it conditionally), so the fields
 * are initialised from the row once and one cell's half-typed capacity cannot
 * carry over to the next.
 */
export default function CellFormModal({ cell, prefill, onClose, onSaved }: CellFormModalProps) {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [form, setForm] = useState<CellForm>(() => draftOf(cell, prefill));
    const [makerModalOpen, setMakerModalOpen] = useState(false);
    const [newMaker, setNewMaker] = useState('');

    const { data: manufacturers = [] } = useQuery({
        queryKey: directorKeys.cellManufacturers(),
        queryFn: () => directorApi.getCellManufacturers(),
    });

    // «Ж-10»: the shelves a cell may be bought onto — the warehouse's own list.
    const materialsQuery = useQuery({
        queryKey: directorKeys.materials(),
        queryFn: () => directorApi.getMaterials(),
    });
    const materials = materialsQuery.data ?? [];

    const set = (patch: Partial<CellForm>) => setForm((current) => ({ ...current, ...patch }));

    // The cell's own shelf stays in the list even when the list does not carry
    // it (not loaded, or not readable with this person's rights): a dropdown
    // that dropped the value it shows would unlink the cell on an unrelated save.
    const linkedMissing =
        cell?.material_id != null &&
        !materials.some((material) => material.id === cell.material_id)
            ? [
                  {
                      value: String(cell.material_id),
                      label: cell.material_name ?? `№${cell.material_id}`,
                  },
              ]
            : [];
    const materialOptions = [
        { value: NO_MATERIAL, label: "Не прив'язано" },
        ...materials.map((material) => ({ value: String(material.id), label: material.name })),
        ...linkedMissing,
    ];

    // The row's own maker is kept in the list even if it has since been retired
    // — the same guard the weight-unit selector carries. The server leaves
    // retired makers out of this list on purpose, and a dropdown that silently
    // dropped the value it is showing would repoint the cell to somebody else
    // the moment the director saved an unrelated field. The label comes off the
    // cell, which is where the name of a maker the list no longer carries is.
    const retiredMaker =
        cell?.manufacturer_code != null &&
        !manufacturers.some((maker) => maker.code === cell.manufacturer_code)
            ? [{ value: cell.manufacturer_code, label: cell.manufacturer }]
            : [];

    const makerOptions = [
        // Not a placeholder and not an omission: three cards in the plant's own
        // catalogue are built on cells whose maker nobody has written down, so
        // «no maker» is an answer this form has to be able to give.
        { value: NO_MAKER, label: 'Виробник не вказано' },
        ...manufacturers.map((maker) => ({ value: maker.code, label: maker.name })),
        ...retiredMaker,
        { value: ADD_MAKER, label: 'Інший виробник…' },
    ];

    const addMakerMutation = useMutation({
        mutationFn: (name: string) => directorApi.createCellManufacturer(name),
        onSuccess: (res) => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.cellManufacturers() });
            // Chosen straight away: the person opened this box because they
            // needed this maker on the cell in front of them.
            set({ manufacturer_code: res.data.code });
            setMakerModalOpen(false);
            toast.success(`Виробника «${res.data.name}» додано`);
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося додати виробника', 6000),
    });

    const saveMutation = useMutation({
        mutationFn: () => {
            const payload: BatteryCellPayload = {
                code: form.code,
                manufacturer_code: form.manufacturer_code || null,
                model: orNull(form.model),
                form_factor: form.form_factor,
                chemistry: orNull(form.chemistry),
                capacity_mah: toCount(form.capacity_mah),
                nominal_voltage_mv: toCount(form.nominal_voltage_mv),
                max_discharge_ma: toCount(form.max_discharge_ma),
                datasheet_url: orNull(form.datasheet_url),
                material_id: form.material_id ? Number(form.material_id) : null,
            };
            return cell
                ? directorApi.updateCell(cell.id, payload)
                : directorApi.createCell(payload);
        },
        onSuccess: (res) => {
            toast.success(
                cell ? `Елемент «${res.data.code}» збережено` : `Елемент «${res.data.code}» додано`,
            );
            onSaved(res.data);
            onClose();
        },
        // Every refusal on this form is a sentence the server wrote — which of
        // the three electrical values is not a measurement, why the datasheet
        // link was not stored, that the code is already in the directory but
        // retired. Repeating any of them here would be a second wording of the
        // same rule, free to drift from the one that actually refuses.
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти елемент', 6000),
    });

    return (
        <>
            <Modal
                isOpen
                onClose={onClose}
                title={cell ? `Елемент «${cell.code}»` : 'Новий елемент'}
                size="lg"
                footer={
                    <Button
                        variant="success"
                        size="lg"
                        className="flex-1"
                        onClick={() => saveMutation.mutate()}
                        isLoading={saveMutation.isPending}
                        disabled={!form.code || !form.form_factor}
                    >
                        <Save size={16} aria-hidden="true" />
                        Зберегти
                    </Button>
                }
            >
                <div className="flex flex-col gap-4">
                    <div className="flex flex-col gap-3 sm:flex-row">
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Код елемента"
                                value={form.code}
                                maxLength={7}
                                disabled={cell !== null}
                                onChange={(e) => set({ code: upperCode(e.target.value) })}
                                hint={
                                    cell
                                        ? 'Код не змінюється: він є частиною артикулів'
                                        : 'До 7 великих латинських літер і цифр — довший не вміститься на наклейку'
                                }
                            />
                        </div>
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Форм-фактор"
                                value={form.form_factor}
                                maxLength={8}
                                onChange={(e) => set({ form_factor: upperCode(e.target.value) })}
                                hint="3–8 великих латинських літер і цифр, наприклад «21700» або «SHP320»"
                            />
                        </div>
                    </div>

                    <Select
                        label="Виробник"
                        value={form.manufacturer_code}
                        options={makerOptions}
                        onChange={(e) => {
                            const chosen = e.target.value;
                            if (chosen === ADD_MAKER) {
                                setNewMaker('');
                                setMakerModalOpen(true);
                                return;
                            }
                            set({ manufacturer_code: chosen });
                        }}
                    />

                    <div className="flex flex-col gap-3 sm:flex-row">
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Модель"
                                value={form.model}
                                maxLength={60}
                                onChange={(e) => set({ model: e.target.value })}
                                hint="Як написано на самому елементі, наприклад «INR21700-50E»"
                            />
                        </div>
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Хімія"
                                value={form.chemistry}
                                maxLength={20}
                                onChange={(e) => set({ chemistry: e.target.value })}
                                hint="Наприклад «Li-ion»"
                            />
                        </div>
                    </div>

                    <div className="flex flex-col gap-3 sm:flex-row">
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Ємність, мАг"
                                type="tel"
                                inputMode="numeric"
                                value={form.capacity_mah}
                                onChange={(e) => set({ capacity_mah: digitsOnly(e.target.value) })}
                            />
                        </div>
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Напруга, мВ"
                                type="tel"
                                inputMode="numeric"
                                value={form.nominal_voltage_mv}
                                onChange={(e) =>
                                    set({ nominal_voltage_mv: digitsOnly(e.target.value) })
                                }
                            />
                        </div>
                        <div className="min-w-0 sm:flex-1">
                            <Input
                                label="Струмовіддача, мА"
                                type="tel"
                                inputMode="numeric"
                                value={form.max_discharge_ma}
                                onChange={(e) =>
                                    set({ max_discharge_ma: digitsOnly(e.target.value) })
                                }
                            />
                        </div>
                    </div>

                    {/* Says what the three numbers are FOR, at the place they are
                        typed. Without all three the card editor offers no derived
                        label lines at all — `derivedLines` returns an empty list —
                        and a director filling in two of them deserves to know that
                        before they discover it on the card a week later. */}
                    <p className="text-sm text-ink-muted">
                        Усі три значення потрібні, щоб конструктор підставив рядки наклейки на
                        картці батареї.
                    </p>

                    <Select
                        label="Матеріал складу"
                        value={form.material_id}
                        options={materialOptions}
                        onChange={(e) => set({ material_id: e.target.value })}
                        hint={
                            materialsQuery.isError
                                ? `Склад не завантажився: ${materialsQuery.error.message}`
                                : 'Тоді елементи в комплектуючих кожної картки на цьому елементі рахуються самі: S × P за артикулом'
                        }
                    />

                    <Input
                        label="Посилання на datasheet"
                        type="url"
                        value={form.datasheet_url}
                        maxLength={500}
                        onChange={(e) => set({ datasheet_url: e.target.value })}
                        hint="Має починатися з «http://» або «https://»"
                    />

                    {/* Edit mode only: a row being created has no id yet, and an
                        upload needs somewhere to go. A cell may carry a model as
                        well as a photograph — one element is one part, so the
                        layer rules do not run on it and the viewer shows no
                        switches.
                        `canManage` is not a prop because the only door into
                        edit mode is `CellsPanel`'s «Змінити», which is itself
                        behind `manage_system` — the same right the upload route
                        asks for. The create door — the article builder's
                        «Інший елемент…» — arrives with `cell` null and so never
                        reaches this block. */}
                    {cell !== null && (
                        <div className="border-t border-line pt-4">
                            <MediaPanel
                                ownerKind="cell"
                                ownerId={cell.id}
                                label={cell.code}
                                media={cell.media ?? null}
                                canManage
                                onChanged={() => {
                                    void queryClient.invalidateQueries({
                                        queryKey: directorKeys.cells(),
                                    });
                                }}
                            />
                        </div>
                    )}
                </div>
            </Modal>

            <Modal
                isOpen={makerModalOpen}
                onClose={() => setMakerModalOpen(false)}
                title="Новий виробник елементів"
                footer={
                    <Button
                        variant="primary"
                        size="lg"
                        onClick={() => addMakerMutation.mutate(newMaker.trim())}
                        isLoading={addMakerMutation.isPending}
                        disabled={!newMaker.trim()}
                    >
                        <Plus size={16} aria-hidden="true" />
                        Додати
                    </Button>
                }
            >
                <Input
                    label="Як його називають"
                    value={newMaker}
                    maxLength={60}
                    onChange={(e) => setNewMaker(e.target.value)}
                    hint="Наприклад «Molicel». Код для бази транслітерується на сервері"
                />
            </Modal>
        </>
    );
}
