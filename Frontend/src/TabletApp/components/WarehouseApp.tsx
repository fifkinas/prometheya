import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';

// 🔥 Починаємо ЕТАП 5 (Типізація): чітко описуємо структуру матеріалу
interface Material {
    id: number;
    name: string;
    current_stock: number;
    unit: string;
}

export default function WarehouseApp() {
    const queryClient = useQueryClient();

    // Заглушка. Пізніше тут буде const { adminCode } = useAuthStore()
    const adminCode = "YOUR_ADMIN_CODE";

    // 🔥 ФІКС: Вказуємо, що ми очікуємо саме масив Material[]
    const { data: materials, isLoading } = useQuery<Material[]>({
        queryKey: ['materials'],
        queryFn: () => directorApi.getMaterials(adminCode)
    });

    const transactionMutation = useMutation({
        mutationFn: (data: { id: number, amount: number, type: 'IN' | 'OUT', comment: string }) =>
            directorApi.addTransaction(adminCode, data.id, data.amount, data.type, data.comment),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['materials'] });
        }
    });

    if (isLoading) {
        return (
            <div className="flex h-screen items-center justify-center bg-gray-900">
                <div className="text-xl font-bold text-yellow-500 animate-pulse">Завантаження складу...</div>
            </div>
        );
    }

    return (
        <div className="min-h-screen bg-gray-900 p-6 md:p-10 text-white font-sans">
            <header className="mb-10 flex items-center justify-between border-b border-gray-800 pb-6">
                <div>
                    <h1 className="text-4xl font-black text-yellow-500 tracking-tight uppercase">Склад 2.0</h1>
                    <p className="text-gray-400 font-medium mt-1">Панель управління комірника</p>
                </div>
                <div className="bg-gray-800 px-4 py-2 rounded-xl border border-gray-700 shadow-inner">
                    <span className="text-sm font-bold text-gray-400 uppercase">Статус системи:</span>
                    <span className="ml-2 inline-block w-3 h-3 bg-green-500 rounded-full animate-pulse"></span>
                </div>
            </header>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-6">
                {/* 🔥 ФІКС: materials — це ВЖЕ масив, .data більше не потрібен */}
                {materials?.map((mat) => (
                    <div key={mat.id} className="bg-gray-800 rounded-3xl p-6 shadow-lg border border-gray-700 transition-all hover:border-yellow-500 hover:shadow-yellow-500/10 hover:-translate-y-1">
                        <h3 className="text-xl font-bold text-gray-100">{mat.name}</h3>

                        <div className="mt-4 flex items-end gap-2">
                            <span className="text-5xl font-black text-white">{mat.current_stock}</span>
                            <span className="text-gray-400 font-bold mb-1">{mat.unit}</span>
                        </div>

                        <div className="mt-8 flex gap-3">
                            <button
                                onClick={() => transactionMutation.mutate({ id: mat.id, amount: 10, type: 'IN', comment: 'Ручне поповнення' })}
                                disabled={transactionMutation.isPending}
                                className="flex-1 bg-green-500/10 text-green-400 border border-green-500/20 font-bold py-3 rounded-2xl hover:bg-green-500/20 transition-colors active:scale-95 disabled:opacity-50"
                            >
                                + Прихід
                            </button>
                            <button
                                onClick={() => transactionMutation.mutate({ id: mat.id, amount: -10, type: 'OUT', comment: 'Ручне списання' })}
                                disabled={transactionMutation.isPending}
                                className="flex-1 bg-red-500/10 text-red-400 border border-red-500/20 font-bold py-3 rounded-2xl hover:bg-red-500/20 transition-colors active:scale-95 disabled:opacity-50"
                            >
                                - Видача
                            </button>
                        </div>
                    </div>
                ))}
            </div>
        </div>
    );
}