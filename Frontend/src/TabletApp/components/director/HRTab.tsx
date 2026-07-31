import { useMemo } from 'react';
import { shortenName, REASON_LABELS } from './director.utils';

interface HRTabProps {
    data: any;
}

export default function HRTab({ data }: HRTabProps) {
    const { liveAttendance, workers } = data;

    // 🔥 Фільтруємо тих, хто сьогодні відсутній
    const absentees = useMemo(() => {
        const result: any[] = [];
        liveAttendance.forEach((record: any) => {
            if (!record.marks || record.marks.length === 0) return;
            const latestMark = record.marks[0];

            if (!latestMark.is_present) {
                // Шукаємо додаткову інфу по працівнику (посаду)
                const workerObj = workers.find((w: any) => w.full_name === record.worker_name);

                result.push({
                    id: workerObj?.id || Math.random(),
                    name: record.worker_name,
                    role: workerObj?.specialization || 'Різноробочий',
                    reason: latestMark.absence_reason || 'truancy',
                    foreman: latestMark.foreman
                });
            }
        });
        return result;
    }, [liveAttendance, workers]);

    // Рахуємо статистику
    const stats = useMemo(() => {
        return {
            sick: absentees.filter(a => a.reason === 'sick').length,
            vacation: absentees.filter(a => a.reason === 'vacation').length,
            personal: absentees.filter(a => a.reason === 'personal').length,
            truancy: absentees.filter(a => a.reason === 'truancy').length,
            total: absentees.length
        };
    }, [absentees]);

    const getReasonColor = (reason: string) => {
        switch(reason) {
            case 'sick': return 'text-blue-400 bg-blue-500/10 border-blue-500/30';
            case 'vacation': return 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30';
            case 'personal': return 'text-yellow-400 bg-yellow-500/10 border-yellow-500/30';
            case 'truancy': return 'text-red-400 bg-red-500/10 border-red-500/30';
            default: return 'text-gray-400 bg-gray-500/10 border-gray-500/30';
        }
    };

    return (
        <div className="flex flex-col gap-6 animate-in fade-in duration-300">
            {/* 📊 СТАТИСТИКА */}
            <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
                <div className="bg-gray-900 border border-gray-800 rounded-2xl p-5 flex flex-col items-center justify-center shadow-lg">
                    <span className="text-gray-500 font-bold text-xs uppercase tracking-wider mb-2">Всього відсутніх</span>
                    <span className="text-4xl font-black text-white">{stats.total}</span>
                </div>
                <div className="bg-blue-500/5 border border-blue-500/20 rounded-2xl p-5 flex flex-col items-center justify-center shadow-lg">
                    <span className="text-blue-500 font-bold text-xs uppercase tracking-wider mb-2">Лікарняні</span>
                    <span className="text-4xl font-black text-blue-400">{stats.sick}</span>
                </div>
                <div className="bg-emerald-500/5 border border-emerald-500/20 rounded-2xl p-5 flex flex-col items-center justify-center shadow-lg">
                    <span className="text-emerald-500 font-bold text-xs uppercase tracking-wider mb-2">Відпустки</span>
                    <span className="text-4xl font-black text-emerald-400">{stats.vacation}</span>
                </div>
                <div className="bg-yellow-500/5 border border-yellow-500/20 rounded-2xl p-5 flex flex-col items-center justify-center shadow-lg">
                    <span className="text-yellow-500 font-bold text-xs uppercase tracking-wider mb-2">За свій рахунок</span>
                    <span className="text-4xl font-black text-yellow-400">{stats.personal}</span>
                </div>
                <div className="bg-red-500/5 border border-red-500/20 rounded-2xl p-5 flex flex-col items-center justify-center shadow-lg">
                    <span className="text-red-500 font-bold text-xs uppercase tracking-wider mb-2">Прогули</span>
                    <span className="text-4xl font-black text-red-400">{stats.truancy}</span>
                </div>
            </div>

            {/* 📋 СПИСОК ВІДСУТНІХ */}
            <div className="bg-gray-900 border border-gray-800 rounded-3xl p-6 shadow-xl">
                <h2 className="text-xl font-black text-white uppercase tracking-wider mb-6 flex items-center gap-3">
                    📅 Календар відсутностей (Сьогодні)
                </h2>

                {absentees.length === 0 ? (
                    <div className="text-center py-12 border border-dashed border-gray-700 rounded-2xl">
                        <span className="text-4xl mb-3 block">👍</span>
                        <p className="text-gray-400 font-bold text-lg">Сьогодні всі на зміні!</p>
                    </div>
                ) : (
                    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                        {absentees.map((person) => (
                            <div key={person.id} className="bg-gray-800 rounded-2xl p-5 border border-gray-700 flex flex-col gap-4">
                                <div className="flex justify-between items-start">
                                    <div>
                                        <h3 className="text-lg font-black text-white">{shortenName(person.name)}</h3>
                                        <p className="text-xs font-bold text-gray-500 uppercase mt-1">Відмітив: {shortenName(person.foreman)}</p>
                                    </div>
                                    <span className={`px-3 py-1 rounded-lg text-xs font-black uppercase border ${getReasonColor(person.reason)}`}>
                                        {REASON_LABELS[person.reason] || 'Відсутній'}
                                    </span>
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}