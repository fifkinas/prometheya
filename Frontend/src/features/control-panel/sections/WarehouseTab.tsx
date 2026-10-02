import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ArrowDownToLine, ArrowUpFromLine, Pencil } from 'lucide-react';
import { catalogThumbUrl } from '@/api/catalog.api';
import { directorApi, type Material } from '@/api/director.api';
import { orderKeys } from '@/api/queryKeys';
import { useForemenQuery } from '@/features/staff/api/staffQueries';
import { Button, useToast } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';

import WarehouseTxModal from '@/TabletApp/components/modals/WarehouseTxModal';
import { ScanWriteOffCard } from './warehouse/ScanWriteOffCard';
import WarehouseMaterialModal from '@/TabletApp/components/modals/WarehouseMaterialModal';

interface WarehouseTabProps {
    materials: Material[];
    specs: unknown[];
    loadData: () => void;
    /** Session permissions — write actions render for manage_warehouse only. */
    permissions: string[];
}

export default function WarehouseTab({ materials, loadData, permissions }: WarehouseTabProps) {
    const canWrite = permissions.includes('manage_warehouse');
    const toast = useToast();
    const navigate = useNavigate();
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<Material | null>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>('');
    const [txOrderId, setTxOrderId] = useState<string>('');
    const queryClient = useQueryClient();

    const [editModalOpen, setEditModalOpen] = useState(false);
    const [createModalOpen, setCreateModalOpen] = useState(false);
    const [editName, setEditName] = useState('');
    const [editUnit, setEditUnit] = useState('шт');
    // What kind of part this is, or null for «вид не вказано» — the state every
    // material on the plant is in today, because the dictionary arrived after
    // them and nothing guessed a kind on their behalf.
    const [editKind, setEditKind] = useState<string | null>(null);
    const [isSubmitting, setIsSubmitting] = useState(false);

    // Shared with the standalone warehouse screen: one roster request serves
    // both, instead of two copies of the same filter racing for one cache key.
    const { data: foremenList } = useForemenQuery();

    const openTxModal = (material: Material, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material);
        setTxType(type);
        setTxAmount('');
        setTxComment(type === 'IN' ? 'Прихід від постачальника' : 'Ручна видача');
        setTargetForemanId('');
        setTxOrderId('');
        setTxModalOpen(true);
    };

    const openEditModal = (material: Material) => {
        setSelectedMaterial(material);
        setEditName(material.name);
        setEditUnit(material.unit);
        setEditKind(material.kind);
        setEditModalOpen(true);
    };

    const openCreateModal = () => {
        setEditName('');
        setEditUnit('шт');
        setEditKind(null);
        setCreateModalOpen(true);
    };

    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) {
            toast.warning('Вкажіть суму');
            return;
        }
        if (!selectedMaterial) return;
        setIsSubmitting(true);
        try {
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);
            await directorApi.addTransaction(
                selectedMaterial.id,
                finalAmount,
                txType,
                txComment,
                targetForemanId ? Number(targetForemanId) : undefined,
                txType === 'IN' && txOrderId ? Number(txOrderId) : undefined,
            );
            setTxModalOpen(false);
            loadData();
            // A receipt may have turned an order green («У-6»).
            if (txType === 'IN') void queryClient.invalidateQueries({ queryKey: orderKeys.all });
        } catch (error) {
            // ApiError already unwraps FastAPI's `detail`; the axios-shaped
            // `error.response.data.detail` this used to read never existed here.
            toast.error(error instanceof Error ? error.message : 'Збій', 6000);
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleEditMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) {
            toast.warning('Заповніть усі поля');
            return;
        }
        if (!selectedMaterial) return;
        setIsSubmitting(true);
        try {
            await directorApi.updateMaterial(selectedMaterial.id, editName, editUnit, editKind);
            setEditModalOpen(false);
            loadData();
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Не вдалося зберегти матеріал');
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleCreateMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) {
            toast.warning('Заповніть усі поля');
            return;
        }
        setIsSubmitting(true);
        try {
            await directorApi.createMaterial(editName, editUnit, 0, editKind);
            setCreateModalOpen(false);
            loadData();
        } catch {
            toast.error('Не вдалося створити — можливо, такий матеріал уже є', 6000);
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <div className="flex flex-col gap-5 animate-fade-in pb-10">
            <WarehouseTxModal
                isOpen={txModalOpen}
                material={selectedMaterial}
                txType={txType}
                amount={txAmount}
                setAmount={setTxAmount}
                comment={txComment}
                setComment={setTxComment}
                targetForemanId={targetForemanId}
                setTargetForemanId={setTargetForemanId}
                orderId={txOrderId}
                setOrderId={setTxOrderId}
                foremenList={foremenList || []}
                isSubmitting={isSubmitting}
                onClose={() => setTxModalOpen(false)}
                onSubmit={handleTransaction}
            />

            <WarehouseMaterialModal
                isOpen={editModalOpen || createModalOpen}
                isCreate={createModalOpen}
                editName={editName}
                setEditName={setEditName}
                editUnit={editUnit}
                setEditUnit={setEditUnit}
                editKind={editKind}
                setEditKind={setEditKind}
                material={selectedMaterial}
                onMediaChanged={loadData}
                canManageMedia={canWrite}
                isSubmitting={isSubmitting}
                onClose={() => {
                    setEditModalOpen(false);
                    setCreateModalOpen(false);
                }}
                onSubmit={createModalOpen ? handleCreateMaterial : handleEditMaterial}
            />

            <div className="bg-surface border border-surface-raised p-5 rounded-lg flex justify-between items-center flex-wrap gap-4 shadow-md">
                <div className="flex min-w-0 items-center gap-3">
                    <h2 className="text-lg font-semibold text-ink m-0">Управління складом</h2>
                    <span className="shrink-0 whitespace-nowrap bg-surface-hover px-2 py-1 rounded-md text-xs text-ink-muted font-semibold">
                        {materials.length} поз.
                    </span>
                </div>
                <div className="flex flex-wrap gap-3 w-full sm:w-auto">
                    <Button
                        variant="secondary"
                        size="sm"
                        className="flex-1 sm:flex-none"
                        onClick={openCreateModal}
                    >
                        Додати матеріал
                    </Button>
                    <Button
                        variant="ghost"
                        size="sm"
                        className="flex-1 sm:flex-none"
                        onClick={() => void navigate('/warehouse')}
                    >
                        Перейти у WMS
                    </Button>
                </div>
            </div>

            <ScanWriteOffCard canWrite={canWrite} />

            {materials.length === 0 ? (
                <div className="p-10 text-center border border-dashed border-line-strong rounded-lg text-ink-subtle font-semibold">
                    Склад порожній.
                </div>
            ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                    {materials.map((mat) => {
                        const isOut = mat.current_stock <= 0;
                        return (
                            // Low stock is the value in danger plus a dot —
                            // never a full red card.
                            <div
                                key={mat.id}
                                className="bg-canvas border border-line rounded-lg p-5 flex flex-col gap-4 transition-colors"
                            >
                                <div className="flex justify-between items-start gap-2">
                                    {/* The picture the operator recognises the
                                        thing by. A nickel strip and a copper
                                        one differ by a word in the name and by
                                        colour on the shelf. */}
                                    <CatalogThumb
                                        src={catalogThumbUrl('material', mat.id, mat.media)}
                                        label={mat.name}
                                        size="sm"
                                    />
                                    {/* break-words, not truncate: a material
                                        name is what the card is about, and
                                        «Електроліт сірчанокислий» has to be
                                        readable in full even in one column. */}
                                    <h3 className="m-0 min-w-0 flex-1 break-words text-base text-ink font-semibold">
                                        {mat.name}
                                    </h3>
                                    {canWrite && (
                                        // -m-2 keeps the pencil where the eye
                                        // expects it while the tap target it
                                        // sits in is a full 44px.
                                        <button
                                            onClick={() => openEditModal(mat)}
                                            aria-label={`Редагувати матеріал ${mat.name}`}
                                            className="-m-2 flex h-11 w-11 shrink-0 items-center justify-center bg-transparent border-none text-ink-subtle hover:text-ink cursor-pointer transition-colors"
                                        >
                                            <Pencil size={16} aria-hidden="true" />
                                        </button>
                                    )}
                                </div>
                                <div className="flex items-baseline gap-2">
                                    {isOut && (
                                        <span
                                            aria-hidden="true"
                                            className="h-1.5 w-1.5 self-center rounded-full bg-danger"
                                        />
                                    )}
                                    <span
                                        className={`text-3xl font-semibold tnum ${isOut ? 'text-danger' : 'text-ink'}`}
                                    >
                                        {mat.current_stock.toFixed(1)}
                                    </span>
                                    <span className="shrink-0 text-ink-subtle font-semibold">
                                        {mat.unit}
                                    </span>
                                </div>
                                {canWrite && (
                                    <div className="flex gap-2 mt-auto">
                                        <button
                                            onClick={() => openTxModal(mat, 'IN')}
                                            className="flex-1 inline-flex min-h-11 items-center justify-center gap-2 bg-surface text-success hover:bg-surface-hover border border-surface-raised py-2.5 rounded-md font-semibold text-xs transition-colors cursor-pointer"
                                        >
                                            <ArrowDownToLine size={16} aria-hidden="true" />
                                            Прийом
                                        </button>
                                        <button
                                            onClick={() => openTxModal(mat, 'OUT')}
                                            disabled={isOut}
                                            className={`flex-1 inline-flex min-h-11 items-center justify-center gap-2 py-2.5 rounded-md font-semibold text-xs transition-colors border border-surface-raised cursor-pointer disabled:opacity-50 ${isOut ? 'bg-surface text-ink-muted' : 'bg-surface text-danger hover:bg-surface-hover'}`}
                                        >
                                            <ArrowUpFromLine size={16} aria-hidden="true" />
                                            Видача
                                        </button>
                                    </div>
                                )}
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}
