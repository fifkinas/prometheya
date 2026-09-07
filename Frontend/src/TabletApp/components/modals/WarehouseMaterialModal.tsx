import { useQuery } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select } from '@/components/ui';

/**
 * «Вид не вказано» — the state every material the plant already holds is in.
 *
 * The dictionary has no «інше» row on purpose, so absence is a real answer and
 * not a bucket. A `<select>` value is a string, so null travels as the empty
 * string here and is turned back into null on the way out.
 */
const NO_KIND = '';

interface WarehouseMaterialModalProps {
    isOpen: boolean;
    isCreate: boolean;
    editName: string;
    setEditName: (val: string) => void;
    editUnit: string;
    setEditUnit: (val: string) => void;
    /**
     * What kind of part this is — a `material_kinds.code`, or null meaning
     * «вид не вказано». Both props are optional, and the «Вид» field renders
     * only when both are given.
     *
     * That gate is deliberate. `PUT /warehouse/materials/{id}` reads an absent
     * `kind` as «leave it alone» — so a caller that does not send the field on
     * every save would be showing a dropdown whose value never reaches the
     * server, and a kind chosen, saved and gone is worse than no field at all.
     * A caller wires these two props on the same day it starts sending `kind`.
     */
    editKind?: string | null;
    setEditKind?: (val: string | null) => void;
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

export default function WarehouseMaterialModal({
    isOpen,
    isCreate,
    editName,
    setEditName,
    editUnit,
    setEditUnit,
    editKind,
    setEditKind,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseMaterialModalProps) {
    // The dictionary is fetched here rather than handed in as a prop: the same
    // modal opens from the battery card as «Нова комплектуюча…», where there is
    // no warehouse screen above it holding a list of kinds.
    const kindsQuery = useQuery({
        queryKey: directorKeys.materialKinds(),
        queryFn: () => directorApi.getMaterialKinds(),
        enabled: isOpen && setEditKind !== undefined,
    });

    const currentKind = editKind ?? NO_KIND;
    const kindOptions = [
        { value: NO_KIND, label: 'Без виду' },
        ...(kindsQuery.data ?? [])
            .filter((kind) => kind.is_active)
            .map((kind) => ({ value: kind.code, label: kind.label_uk })),
    ];
    // The same guard the weight-unit selector carries: a kind that was retired
    // after somebody chose it stays in the list of the material that names it,
    // or saving an unrelated field would quietly reclassify the material. Its
    // own code is the label because a retired row's Ukrainian is not in the
    // answer — which is also what shows for the moment before the answer lands.
    if (!kindOptions.some((option) => option.value === currentKind)) {
        kindOptions.push({ value: currentKind, label: currentKind });
    }

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title={isCreate ? 'Новий матеріал' : 'Редагувати матеріал'}
            size="sm"
            className="max-w-[400px] border-2 border-info"
            footer={
                <div className="flex w-full gap-3">
                    <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        size="lg"
                        className="flex-[2]"
                        onClick={onSubmit}
                        isLoading={isSubmitting}
                    >
                        Зберегти
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <Input
                    label="Назва (напр. Нікель 0.15)"
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    autoFocus
                />
                <Input
                    label="Одиниці (шт, кг, м)"
                    value={editUnit}
                    onChange={(e) => setEditUnit(e.target.value)}
                />
                {setEditKind && (
                    <Select
                        label="Вид"
                        value={currentKind}
                        options={kindOptions}
                        disabled={kindsQuery.isPending}
                        onChange={(e) =>
                            setEditKind(e.target.value === NO_KIND ? null : e.target.value)
                        }
                        error={
                            kindsQuery.isError
                                ? `Види комплектуючих не завантажилися: ${kindsQuery.error.message}. Оновіть сторінку — матеріал зберігається і без виду.`
                                : undefined
                        }
                        hint="За видом комплектуючі згруповані в картці батареї"
                    />
                )}
            </div>
        </Modal>
    );
}
