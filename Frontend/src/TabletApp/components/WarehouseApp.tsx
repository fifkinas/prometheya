import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useAuthStore } from '@/store/useAuthStore'; // 🔥 Підключаємо реальну авторизацію

export default function WarehouseApp() {
    const queryClient = useQueryClient();

    // 🔥 Отримуємо реальний токен замість заглушки
    const { workerCode: adminCode } = useAuthStore();

    // 🔥 ZUSTAND: Беремо стан і екшени з глобального сховища
    const {
        searchQuery, setSearchQuery,
        isModalOpen, selectedMaterialId, selectedMaterialName, transactionType,
        openTransactionModal, closeModal
    } = useWarehouseStore();

    // Локальний стейт для інпутів всередині модалки
    const [amount, setAmount] = useState<string>('');
    const [comment, setComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>(''); // 🔥 НОВЕ: ID бригадира для Telegram

    // 🔥 REACT QUERY: Завантаження матеріалів
    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: ['materials', adminCode],
        queryFn: () => directorApi.getMaterials(adminCode!),
        enabled: !!adminCode // Не робимо запит, якщо немає токена
    });

    // 🔥 REACT QUERY: Завантажуємо список бригадирів (для Telegram-запитів)
    const { data: foremenList } = useQuery({
        queryKey: ['foremen_list', adminCode],
        queryFn: async () => {
            const res = await fetch('/api/v1/admin/leaderboard', { headers: { 'admin-code': adminCode! } });
            const json = await res.json();
            // Відфільтровуємо тільки бригадирів та керівників змін
            return json.data?.filter((w: any) => w.system_role === 'sub_admin' || w.system_role === 'shift_supervisor') || [];
        },
        enabled: !!adminCode
    });

    // Хелпер для повного очищення форми при закритті
    const handleCloseModal = () => {
        closeModal();
        setAmount('');
        setComment('');
        setTargetForemanId('');
    };

    // 🔥 REACT QUERY: Мутація (Прихід / Видача)
    const transactionMutation = useMutation({
        mutationFn: () => directorApi.addTransaction(
            adminCode!,
            selectedMaterialId!,
            Number(amount),
            transactionType!,
            comment || (transactionType === 'IN' ? 'Ручне поповнення' : 'Видача в цех'),
            targetForemanId ? Number(targetForemanId) : undefined // 🔥 Передаємо ID для Telegram
        ),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['materials'] }); // Авто-оновлення цифр
            handleCloseModal();
        }
    });

    // Фільтрація
    const filteredMaterials = materials?.filter(m =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase())
    );

    if (isMaterialsLoading) {
        return (
            <div className="flex h-screen items-center justify-center bg-gray-900 text-yellow-500 font-bold text-2xl animate-pulse">
                Завантаження складу...
            </div>
        );
    }

    return (
        <div className="min-h-screen bg-gray-900 p-6 md:p-10 text-white font-sans relative">
            <header className="mb-8 flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-gray-800 pb-6">
                <div>
                    <h1 className="text-4xl font-black text-yellow-500 tracking-tight uppercase">Склад 2.0</h1>
                    <p className="text-gray-400 font-medium mt-1">Управління залишками та транзакціями</p>
                </div>
                <input
                    type="text"
                    placeholder="Пошук матеріалів..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="bg-gray-800 border border-gray-700 rounded-xl px-6 py-3 text-white focus:outline-none focus:border-yellow-500 focus:ring-1 focus:ring-yellow-500 transition-all w-full md:w-72"
                />
            </header>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-6">
                {filteredMaterials?.map((mat) => (
                    <div key={mat.id} className="bg-gray-800 rounded-3xl p-6 shadow-lg border border-gray-700 transition-all hover:border-yellow-500/50">
                        <h3 className="text-xl font-bold text-gray-100">{mat.name}</h3>
                        <div className="mt-4 flex items-end gap-2">
                            <span className="text-5xl font-black text-white">{mat.current_stock}</span>
                            <span className="text-gray-400 font-bold mb-1">{mat.unit}</span>
                        </div>
                        <div className="mt-8 flex gap-3">
                            <button
                                onClick={() => openTransactionModal(mat.id, mat.name, 'IN')}
                                className="flex-1 bg-green-500/10 text-green-400 border border-green-500/20 font-bold py-3 rounded-2xl hover:bg-green-500/20 transition-transform active:scale-95"
                            >
                                + Прихід
                            </button>
                            <button
                                onClick={() => openTransactionModal(mat.id, mat.name, 'OUT')}
                                className="flex-1 bg-red-500/10 text-red-400 border border-red-500/20 font-bold py-3 rounded-2xl hover:bg-red-500/20 transition-transform active:scale-95"
                            >
                                - Видача
                            </button>
                        </div>
                    </div>
                ))}
            </div>

            {/* 🔥 МОДАЛКА */}
            {isModalOpen && (
                <div className="fixed inset-0 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 z-50 animate-in fade-in duration-200">
                    <div className="bg-gray-900 border border-gray-700 rounded-3xl p-8 w-full max-w-md shadow-2xl">
                        <h2 className="text-2xl font-black uppercase mb-2 text-white">
                            {transactionType === 'IN' ? '🟢 Оприбуткування' : '🔴 Видача зі складу'}
                        </h2>
                        <p className="text-gray-400 mb-6 font-bold">{selectedMaterialName}</p>

                        <div className="flex flex-col gap-4">
                            <div>
                                <label className="block text-gray-500 text-sm font-bold mb-2 uppercase">Кількість</label>
                                <input
                                    type="number"
                                    value={amount}
                                    onChange={(e) => setAmount(e.target.value)}
                                    placeholder="Наприклад: 100"
                                    className="w-full bg-gray-800 border border-gray-700 rounded-xl p-4 text-2xl font-black text-white focus:outline-none focus:border-yellow-500"
                                    autoFocus
                                />
                            </div>

                            {/* 🔥 НОВЕ: Вибір бригадира для підтвердження в Telegram (тільки при видачі) */}
                            {transactionType === 'OUT' && (
                                <div>
                                    <label className="block text-gray-500 text-sm font-bold mb-2 uppercase">Кому видаємо? (У Telegram полетить запит)</label>
                                    <select
                                        value={targetForemanId}
                                        onChange={(e) => setTargetForemanId(e.target.value)}
                                        className="w-full bg-gray-800 border border-gray-700 rounded-xl p-4 text-white font-bold focus:outline-none focus:border-yellow-500"
                                    >
                                        <option value="">Не обрано (Без підтвердження)</option>
                                        {foremenList?.map((f: any) => (
                                            <option key={f.id} value={f.id}>{f.full_name}</option>
                                        ))}
                                    </select>
                                </div>
                            )}

                            <div>
                                <label className="block text-gray-500 text-sm font-bold mb-2 uppercase">Коментар (необов'язково)</label>
                                <input
                                    type="text"
                                    value={comment}
                                    onChange={(e) => setComment(e.target.value)}
                                    placeholder="Хто привіз / Кому видано..."
                                    className="w-full bg-gray-800 border border-gray-700 rounded-xl p-4 text-white focus:outline-none focus:border-yellow-500"
                                />
                            </div>
                        </div>

                        <div className="mt-8 flex gap-4">
                            <button
                                onClick={handleCloseModal}
                                className="flex-1 bg-transparent border border-gray-600 text-gray-300 font-bold py-4 rounded-xl hover:bg-gray-800 transition-colors"
                            >
                                Скасувати
                            </button>
                            <button
                                onClick={() => transactionMutation.mutate()}
                                disabled={!amount || transactionMutation.isPending}
                                className={`flex-1 font-bold py-4 rounded-xl text-black transition-transform active:scale-95 ${
                                    transactionType === 'IN' ? 'bg-green-500 hover:bg-green-400' : 'bg-red-500 hover:bg-red-400'
                                } disabled:opacity-50`}
                            >
                                {transactionMutation.isPending ? 'Завантаження...' : 'Підтвердити'}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}