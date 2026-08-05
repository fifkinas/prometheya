import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { createPortal } from 'react-dom';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useAuthStore } from '@/store/useAuthStore';
import { api } from '@/api/client';

export default function WarehouseApp() {
    const queryClient = useQueryClient();
    const { workerCode } = useAuthStore(); // Залишаємо для enabled в useQuery

    const {
        searchQuery, setSearchQuery,
        isModalOpen, selectedMaterialId, selectedMaterialName, transactionType,
        openTransactionModal, closeModal
    } = useWarehouseStore();

    const [amount, setAmount] = useState<string>('');
    const [comment, setComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>('');

    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: ['materials'],
        queryFn: () => directorApi.getMaterials(),
        enabled: !!workerCode
    });

    const { data: foremenList } = useQuery({
        queryKey: ['foremen_list'],
        queryFn: async () => {
            const json = await api.get<{status: string, data: any[]}>('/api/v1/admin/leaderboard');
            return json.data?.filter((w: any) => w.system_role === 'sub_admin' || w.system_role === 'shift_supervisor') || [];
        },
        enabled: !!workerCode
    });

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
            queryClient.invalidateQueries({ queryKey: ['materials'] });
            handleCloseModal();
        }
    });

    const filteredMaterials = materials?.filter(m =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase())
    );

    if (isMaterialsLoading) {
        return <div className="min-h-screen bg-[#09090b] flex justify-center items-center"><div className="text-6xl animate-spin text-white">⏳</div></div>;
    }

    return (
        <div className="w-full min-h-screen bg-[#000000] text-white p-5 md:p-8 font-sans box-border overflow-x-hidden">
            <header className="flex flex-col md:flex-row justify-between items-start md:items-center mb-8 pb-4 border-b border-[#27272a] gap-4">
                <div className="flex flex-col">
                    <h1 className="text-2xl font-black text-[#eab308] uppercase m-0">СКЛАД 2.0</h1>
                    <span className="text-[#a1a1aa] text-sm font-bold uppercase mt-1">
                        Управління залишками та транзакціями
                    </span>
                </div>
                <input
                    type="text"
                    placeholder="🔍 Пошук матеріалів..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="w-full md:max-w-[300px] p-3 bg-[#121214] text-white border border-[#3f3f46] rounded-xl text-[15px] font-bold outline-none focus:border-[#eab308] transition-colors"
                />
            </header>

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5 mb-6">
                {filteredMaterials?.map((mat) => {
                    const isOut = mat.current_stock <= 0;
                    return (
                        <div key={mat.id} className={`flex flex-col gap-4 p-6 rounded-2xl border transition-colors ${isOut ? 'bg-red-500/5 border-red-500/40' : 'bg-[#09090b] border-[#27272a]'}`}>
                            <h3 className="m-0 text-lg text-white font-black">{mat.name}</h3>
                            <div className="flex items-baseline gap-2">
                                <span className={`text-5xl font-black ${isOut ? 'text-red-500' : 'text-white'}`}>
                                    {mat.current_stock.toFixed(1)}
                                </span>
                                <span className="text-[#a1a1aa] font-bold text-lg">{mat.unit}</span>
                            </div>
                            <div className="flex gap-3 mt-auto pt-4">
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'IN')}
                                    className="flex-1 bg-[#10b981] hover:bg-[#059669] text-black font-black uppercase text-sm py-3 rounded-xl transition-transform active:scale-95"
                                >
                                    + Прихід
                                </button>
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'OUT')}
                                    disabled={isOut}
                                    className={`flex-1 font-black uppercase text-sm py-3 rounded-xl transition-transform active:scale-95 ${isOut ? 'bg-[#27272a] text-[#71717a]' : 'bg-[#ef4444] hover:bg-[#dc2626] text-white'}`}
                                >
                                    - Видача
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* МОДАЛКА З ПОРТАЛОМ ДЛЯ ІДЕАЛЬНОГО РЕНДЕРУ */}
            {isModalOpen && createPortal(
                <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-5" onClick={handleCloseModal}>
                    <div className={`bg-[#121214] border-2 rounded-3xl p-8 w-full max-w-[420px] shadow-[0_20px_50px_rgba(0,0,0,0.8)] animate-fade-in-up ${transactionType === 'IN' ? 'border-[#10b981]' : 'border-[#ef4444]'}`} onClick={e => e.stopPropagation()}>
                        <h2 className={`text-xl font-black uppercase m-0 mb-1 ${transactionType === 'IN' ? 'text-[#10b981]' : 'text-[#ef4444]'}`}>
                            {transactionType === 'IN' ? '📥 Оприбуткування' : '📤 Видача зі складу'}
                        </h2>
                        <p className="text-[#a1a1aa] font-bold text-lg mb-6">
                            {selectedMaterialName}
                        </p>

                        <div className="flex flex-col mb-4">
                            <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Кількість:</span>
                            <input
                                type="number"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value)}
                                placeholder="Наприклад: 100"
                                className="w-full p-4 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-2xl font-black text-center outline-none focus:border-[#eab308] transition-colors"
                                autoFocus
                            />
                        </div>

                        {transactionType === 'OUT' && (
                            <div className="flex flex-col mb-4">
                                <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Кому видаємо? (Telegram запит):</span>
                                <select
                                    value={targetForemanId}
                                    onChange={(e) => setTargetForemanId(e.target.value)}
                                    className="w-full p-3.5 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-sm font-bold outline-none focus:border-[#eab308] transition-colors cursor-pointer"
                                >
                                    <option value="">Не обрано (Без підтвердження)</option>
                                    {foremenList?.map((f: any) => (
                                        <option key={f.id} value={f.id}>{f.full_name}</option>
                                    ))}
                                </select>
                            </div>
                        )}

                        <div className="flex flex-col mb-8">
                            <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Коментар (необов'язково):</span>
                            <input
                                type="text"
                                value={comment}
                                onChange={(e) => setComment(e.target.value)}
                                placeholder="Хто привіз / Кому видано..."
                                className="w-full p-3.5 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-sm font-bold outline-none focus:border-[#eab308] transition-colors"
                            />
                        </div>

                        <div className="flex gap-3">
                            <button
                                onClick={handleCloseModal}
                                className="flex-1 bg-transparent border-2 border-[#3f3f46] text-[#a1a1aa] hover:border-[#71717a] hover:text-white rounded-xl py-3.5 font-black uppercase tracking-wider transition-colors"
                            >
                                Скасувати
                            </button>
                            <button
                                onClick={() => transactionMutation.mutate()}
                                disabled={!amount || transactionMutation.isPending}
                                className={`flex-1 rounded-xl py-3.5 font-black uppercase tracking-wider transition-all active:scale-95 disabled:opacity-50 disabled:active:scale-100 ${transactionType === 'IN' ? 'bg-[#10b981] hover:bg-[#059669] text-black' : 'bg-[#ef4444] hover:bg-[#dc2626] text-white'}`}
                            >
                                {transactionMutation.isPending ? '⏳...' : 'Підтвердити'}
                            </button>
                        </div>
                    </div>
                </div>,
                document.body
            )}
        </div>
    );
}