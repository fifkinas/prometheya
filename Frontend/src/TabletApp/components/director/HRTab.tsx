import { useMemo, useState } from 'react';
import { shortenName, getRoleLabel } from './director.utils';

interface HRTabProps {
    data: any;
}

export default function HRTab({ data }: HRTabProps) {
    const { liveAttendance, workers } = data;
    const [searchQuery, setSearchQuery] = useState('');

    const absentees = useMemo(() => {
        let result: any[] = [];
        liveAttendance.forEach((record: any) => {
            if (!record.marks || record.marks.length === 0) return;
            const latestMark = record.marks[0];

            if (!latestMark.is_present) {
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

        if (searchQuery) {
            result = result.filter(r => r.name.toLowerCase().includes(searchQuery.toLowerCase()));
        }

        return result;
    }, [liveAttendance, workers, searchQuery]);

    const stats = useMemo(() => {
        return {
            sick: absentees.filter(a => a.reason === 'sick').length,
            vacation: absentees.filter(a => a.reason === 'vacation').length,
            personal: absentees.filter(a => a.reason === 'personal').length,
            truancy: absentees.filter(a => a.reason === 'truancy').length,
            total: absentees.length
        };
    }, [absentees]);

    const getReasonBadge = (reason: string) => {
        switch (reason) {
            case 'sick': return <span className="badge bg-blue-400/15 text-blue-400 border border-blue-400">Лікарняний</span>;
            case 'vacation': return <span className="badge success">Відпустка</span>;
            case 'personal': return <span className="badge warning">Відгул</span>;
            case 'truancy': return <span className="badge error">Прогул</span>;
            default: return <span className="badge error">Невідомо</span>;
        }
    };

    return (
        <div className="animate-fade-in flex flex-col gap-5 min-w-0">
            <div className="metrics-grid">
                <div className="metric-card flex-col items-center">
                    <span className="metric-title">Всього</span>
                    <h2 className="metric-value text-white">{stats.total}</h2>
                </div>
                <div className="metric-card flex-col items-center">
                    <span className="metric-title text-blue-400">Лікарняні</span>
                    <h2 className="metric-value text-blue-400">{stats.sick}</h2>
                </div>
                <div className="metric-card flex-col items-center">
                    <span className="metric-title text-emerald-500">Відпустки</span>
                    <h2 className="metric-value text-emerald-500">{stats.vacation}</h2>
                </div>
                <div className="metric-card flex-col items-center">
                    <span className="metric-title text-yellow-500">Свій рахунок</span>
                    <h2 className="metric-value text-yellow-500">{stats.personal}</h2>
                </div>
                <div className="metric-card flex-col items-center">
                    <span className="metric-title text-red-500">Прогули</span>
                    <h2 className="metric-value text-red-500">{stats.truancy}</h2>
                </div>
            </div>

            <div className="panel min-w-0">
                <div className="flex justify-between items-center mb-5 flex-wrap gap-4">
                    <h2 className="panel-title !mb-0 !border-none !pb-0">📅 Календар відсутностей (Сьогодні)</h2>
                    <input
                        type="text"
                        placeholder="🔍 Пошук..."
                        className="modal-input max-w-[300px]"
                        value={searchQuery}
                        onChange={e => setSearchQuery(e.target.value)}
                    />
                </div>

                <div className="workers-grid">
                    {absentees.length === 0 ? (
                        <div className="text-[#71717a] text-center w-full p-5 col-span-full font-bold">
                            Сьогодні відсутніх немає. Усі на заводі! 🎉
                        </div>
                    ) : (
                        absentees.map((person) => (
                            <div key={person.id} className="worker-card cursor-default">
                                <div className="w-header">
                                    <div className="w-name">{person.name}</div>
                                    <div className="shrink-0">{getReasonBadge(person.reason)}</div>
                                </div>
                                <div className="w-bottom">
                                    <div className="w-spec-wrapper">
                                        <span className="w-spec">{getRoleLabel(person.role)}</span>
                                        <span className="w-marker">Відмітив: <span className="text-white">{shortenName(person.foreman)}</span></span>
                                    </div>
                                </div>
                            </div>
                        ))
                    )}
                </div>
            </div>
        </div>
    );
}