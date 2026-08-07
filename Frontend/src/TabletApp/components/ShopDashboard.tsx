import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { api } from '@/api/client';

interface PublicLeaderboardRow { full_name: string; today_total: number }
interface PublicShiftRow { foreman_name: string; status: string; submitted_at: string }

export default function ShopDashboard() {
    const [currentTime, setCurrentTime] = useState(new Date());

    // Годинник для телевізора (оновлюється щосекунди)
    useEffect(() => {
        const timer = setInterval(() => setCurrentTime(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    // Телевізор ходить у публічні маршрути: вони віддають лише ім'я та лічильник.
    // Раніше тут стояв захардкоджений admin-code, який потрапляв у бандл
    // і давав повний доступ до API кожному, хто відкрив DevTools.
    const { data: leaderboard } = useQuery({
        queryKey: ['tv_leaderboard'],
        queryFn: () => api.get<{ status: string; data: PublicLeaderboardRow[] }>('/api/v1/public/leaderboard'),
        refetchInterval: 15000,
    });

    const { data: liveShifts } = useQuery({
        queryKey: ['tv_live_shifts'],
        queryFn: () => api.get<{ status: string; data: PublicShiftRow[] }>('/api/v1/public/shifts/live'),
        refetchInterval: 15000,
    });

    // Сортування в useMemo і по копії: .sort() мутує масив на місці,
    // а це той самий об'єкт, що лежить у кеші React Query.
    const topWorkers = useMemo(
        () => [...(leaderboard?.data ?? [])].sort((a, b) => b.today_total - a.today_total).slice(0, 5),
        [leaderboard]
    );
    const activeShifts = liveShifts?.data?.filter((s: any) => s.status !== 'closed' && s.status !== 'exported') || [];

    // Визначаємо загальний статус цеху (Світлофор)
    const getFactoryStatus = () => {
        if (activeShifts.length > 0) return { text: "ВИРОБНИЦТВО АКТИВНЕ", color: "bg-green-500", glow: "shadow-green-500/50" };
        return { text: "ЗМІНУ ЗАКРИТО", color: "bg-red-500", glow: "shadow-red-500/50" };
    };

    const status = getFactoryStatus();

    return (
        <div className="min-h-screen bg-gray-950 text-white font-sans overflow-hidden flex flex-col p-8">

            {/* ШАПКА: Годинник та Світлофор */}
            <header className="flex justify-between items-center mb-10 bg-gray-900 p-6 rounded-3xl border border-gray-800 shadow-2xl">
                <div className="flex flex-col">
                    <span className="text-gray-400 text-2xl font-bold uppercase tracking-widest">Prometheya | Дашборд Цеху</span>
                    <span className="text-7xl font-black text-yellow-500 tracking-tighter">
                        {currentTime.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                    </span>
                </div>

                {/* Світлофор */}
                <div className={`flex items-center gap-6 px-10 py-6 rounded-2xl ${status.color} ${status.glow} shadow-[0_0_50px_rgba(0,0,0,0.5)] bg-opacity-20 border-2 border-opacity-50`}>
                    <div className={`w-12 h-12 rounded-full ${status.color} shadow-[0_0_30px_currentColor] animate-pulse`}></div>
                    <h1 className={`text-4xl font-black tracking-widest ${status.color.replace('bg-', 'text-')}`}>
                        {status.text}
                    </h1>
                </div>
            </header>

            <div className="flex gap-8 flex-1">

                {/* ЛІВА КОЛОНКА: Лідерборд (ТОП-5) */}
                <div className="flex-1 bg-gray-900 rounded-3xl border border-gray-800 p-8 shadow-2xl flex flex-col">
                    <h2 className="text-3xl font-black text-white uppercase tracking-wider mb-8 flex items-center gap-4">
                        🏆 Лідери дня (Друк)
                    </h2>

                    <div className="flex flex-col gap-6 flex-1">
                        {topWorkers.map((worker: any, index: number) => (
                            <div key={worker.id} className="flex items-center justify-between bg-gray-800 p-6 rounded-2xl border border-gray-700">
                                <div className="flex items-center gap-6">
                                    <div className="w-16 h-16 rounded-full bg-gray-700 flex items-center justify-center text-3xl font-black text-yellow-500">
                                        #{index + 1}
                                    </div>
                                    <div>
                                        <h3 className="text-3xl font-bold text-white uppercase">{worker.full_name}</h3>
                                    </div>
                                </div>
                                <div className="text-6xl font-black text-yellow-500">
                                    {worker.today_total} <span className="text-2xl text-gray-500">шт</span>
                                </div>
                            </div>
                        ))}
                        {topWorkers.length === 0 && (
                            <div className="text-gray-500 text-2xl font-bold text-center mt-5">Немає даних за сьогодні</div>
                        )}
                    </div>
                </div>

                {/* ПРАВА КОЛОНКА: Статус бригад та План */}
                <div className="w-1/3 flex flex-col gap-8">

                    {/* Активні бригадири */}
                    <div className="bg-gray-900 rounded-3xl border border-gray-800 p-8 shadow-2xl flex-1">
                        <h2 className="text-3xl font-black text-white uppercase tracking-wider mb-8">
                            👷 На зміні
                        </h2>
                        <div className="flex flex-col gap-4">
                            {activeShifts.length > 0 ? activeShifts.map((shift: any) => (
                                <div key={shift.foreman_id} className="bg-gray-800 p-5 rounded-2xl border-l-4 border-green-500 flex justify-between items-center">
                                    <span className="text-2xl font-bold text-white uppercase">{shift.foreman_name}</span>
                                    <span className="bg-green-500/20 text-green-400 px-4 py-2 rounded-lg font-black tracking-wider">ПРАЦЮЄ</span>
                                </div>
                            )) : (
                                <div className="text-gray-500 text-xl font-bold">Всі зміни закриті</div>
                            )}
                        </div>
                    </div>

                    {/* Інформаційна панель (Залишок до кінця зміни) */}
                    <div className="bg-gradient-to-br from-yellow-600 to-yellow-500 rounded-3xl p-8 shadow-2xl shadow-yellow-500/20 flex flex-col justify-center items-center text-center">
                        <span className="text-yellow-900 font-black text-2xl uppercase tracking-widest mb-2">Кінець зміни через</span>
                        <div className="text-7xl font-black text-black">
                            {/* Проста логіка таймера до 18:00 */}
                            {(() => {
                                const now = new Date();
                                const end = new Date();
                                end.setHours(18, 0, 0, 0);
                                if (now > end) return "00:00";
                                const diff = end.getTime() - now.getTime();
                                const h = Math.floor(diff / (1000 * 60 * 60));
                                const m = Math.floor((diff / (1000 * 60)) % 60);
                                return `${h}г ${m}хв`;
                            })()}
                        </div>
                    </div>

                </div>
            </div>
        </div>
    );
}