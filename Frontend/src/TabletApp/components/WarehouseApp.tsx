import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useAuthStore } from '@/store/useAuthStore';
import { useForemenQuery } from '@/features/staff/api/staffQueries';
import { directorKeys } from '@/api/queryKeys';
import WarehouseTxModal from '@/TabletApp/components/modals/WarehouseTxModal';

export default function WarehouseApp() {
    const queryClient = useQueryClient();
    const { workerCode } = useAuthStore(); // Залишаємо для enabled в useQuery

    const {
        searchQuery, setSearchQuery,
        isModalOpen, selectedMaterialId, transactionType,
        openTransactionModal, closeModal
    } = useWarehouseStore();

    const [amount, setAmount] = useState<string>('');
    const [comment, setComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>('');

    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: directorKeys.materials(),
        queryFn: () => directorApi.getMaterials(),
        enabled: !!workerCode
    });

    // Same hook the director's warehouse tab uses — see staffQueries.
    const { data: foremenList } = useForemenQuery(!!workerCode);

    const handleCloseModal = () => {
        closeModal();
        setAmount('');
        setComment('');
        setTargetForemanId('');
    };

    const transactionMutation = useMutation({
        mutationFn: () => directorApi.addTransaction(
            selectedMaterialId!,
            Number(amount),
            transactionType!,
            comment || (transactionType === 'IN' ? 'Ручне поповнення' : 'Видача в цех'),
            targetForemanId ? Number(targetForemanId) : undefined
        ),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: directorKeys.materials() });
            handleCloseModal();
        }
    });

    const filteredMaterials = materials?.filter(m =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase())
    );

    // Стор тримає лише id та назву, а спільній формі потрібен сам матеріал
    // (їй є що показати, крім назви — наприклад одиниці виміру).
    const selectedMaterial = materials?.find(m => m.id === selectedMaterialId) ?? null;

    if (isMaterialsLoading) {
        return <div className="min-h-screen bg-canvas flex justify-center items-center"><div className="text-6xl animate-spin text-ink">⏳</div></div>;
    }

    return (
        <div className="w-full min-h-screen bg-canvas text-ink p-5 md:p-8 font-sans box-border overflow-x-hidden">
            <header className="flex flex-col md:flex-row justify-between items-start md:items-center mb-8 pb-4 border-b border-surface-hover gap-4">
                <div className="flex flex-col">
                    <h1 className="text-2xl font-black text-accent-text uppercase m-0">СКЛАД 2.0</h1>
                    <span className="text-ink-muted text-sm font-bold uppercase mt-1">
                        Управління залишками та транзакціями
                    </span>
                </div>
                <input
                    type="text"
                    placeholder="🔍 Пошук матеріалів..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="w-full md:max-w-[300px] p-3 bg-canvas text-ink border border-line-strong rounded-xl text-[15px] font-bold outline-none focus:border-accent transition-colors"
                />
            </header>

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5 mb-6">
                {filteredMaterials?.map((mat) => {
                    const isOut = mat.current_stock <= 0;
                    return (
                        <div key={mat.id} className={`flex flex-col gap-4 p-6 rounded-2xl border transition-colors ${isOut ? 'bg-danger/15 border-danger/30' : 'bg-canvas border-surface-hover'}`}>
                            <h3 className="m-0 text-lg text-ink font-black">{mat.name}</h3>
                            <div className="flex items-baseline gap-2">
                                <span className={`text-5xl font-black ${isOut ? 'text-danger' : 'text-ink'}`}>
                                    {mat.current_stock.toFixed(1)}
                                </span>
                                <span className="text-ink-muted font-bold text-lg">{mat.unit}</span>
                            </div>
                            <div className="flex gap-3 mt-auto pt-4">
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'IN')}
                                    className="flex-1 bg-success hover:opacity-90 text-on-accent font-black uppercase text-sm py-3 rounded-xl transition-transform active:scale-95"
                                >
                                    + Прихід
                                </button>
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'OUT')}
                                    disabled={isOut}
                                    className={`flex-1 font-black uppercase text-sm py-3 rounded-xl transition-transform active:scale-95 ${isOut ? 'bg-surface-hover text-ink-subtle' : 'bg-danger-solid hover:opacity-90 text-white'}`}
                                >
                                    - Видача
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* Раніше тут був власний портал, майже байт-у-байт збіг із
                WarehouseTxModal, який уже існував окремим файлом. Дві копії
                однієї форми означають, що будь-яка правка складу має шанс
                потрапити лише в одну з них. */}
            <WarehouseTxModal
                isOpen={isModalOpen}
                material={selectedMaterial}
                txType={transactionType ?? 'IN'}
                amount={amount}
                setAmount={setAmount}
                comment={comment}
                setComment={setComment}
                targetForemanId={targetForemanId}
                setTargetForemanId={setTargetForemanId}
                foremenList={foremenList ?? []}
                isSubmitting={transactionMutation.isPending}
                onClose={handleCloseModal}
                onSubmit={() => transactionMutation.mutate()}
            />
        </div>
    );
}