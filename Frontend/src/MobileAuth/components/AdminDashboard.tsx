import { useState, useEffect, useMemo, useCallback } from 'react';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { useAuthStore } from '@/store/useAuthStore';

interface WorkerStats {
    id: number;
    unique_code: string;
    full_name: string;
    specialization: string;
    today_total: number;
    hourly_rate: number;
    rate_solder: number;
    rate_weld: number;
    rate_assemble: number;
}

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string;
    role: string;
    onPrintClick: (targetCode?: string) => void;
}

const SPECIALIZATIONS = [
    { value: '', label: '-- Без спеціальності --' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'student', label: 'Студент' },
    { value: 'trainee', label: 'Стажер' },
];

export function AdminDashboard({ workerName, workerNumber, role, onPrintClick }: AdminDashboardProps) {
    const { clearAuth } = useAuthStore();

    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);
    const [reportDate, setReportDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [isDownloading, setIsDownloading] = useState<boolean>(false);
    const [logoutConfirm, setLogoutConfirm] = useState(false);

    // 🔥 Загрузка данных: IDOR исправлен (используем куки вместо admin-code)
    useEffect(() => {
        fetch('/api/v1/admin/leaderboard', {
            credentials: 'include'
        })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') setLeaderboard(data.data);
            })
            .catch(err => console.error("Помилка завантаження:", err))
            .finally(() => setIsLoading(false));
    }, []);

    const handleFieldChange = useCallback((workerId: number, field: keyof WorkerStats, value: string | number) => {
        setLeaderboard(prev => prev.map(w => w.id === workerId ? { ...w, [field]: value } : w));
    }, []);

    // 🔥 Сохранение: IDOR исправлен
    const saveWorkerData = async (workerId: number, overrideField?: keyof WorkerStats, overrideValue?: string | number) => {
        const worker = leaderboard.find(w => w.id === workerId);
        if (!worker) return;

        const payload: any = {
            specialization: worker.specialization || '',
            hourly_rate: Number(worker.hourly_rate) || 0,
            rate_solder: Number(worker.rate_solder) || 0,
            rate_weld: Number(worker.rate_weld) || 0,
            rate_assemble: Number(worker.rate_assemble) || 0,
        };

        if (overrideField && overrideValue !== undefined) {
            payload[overrideField] = overrideValue;
        }

        try {
            await fetch(`/api/v1/admin/worker/${workerId}/specialization`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify(payload)
            });
        } catch (error) {
            console.error("Не вдалося оновити дані");
        }
    };

    // 🔥 Экспорт: IDOR исправлен
    const downloadExcelReport = async () => {
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/admin/export/daily_shift?target_date=${reportDate}`, {
                credentials: 'include'
            });
            if (res.status === 403) { alert('У вас немає прав!'); return; }
            if (!res.ok) { alert('Закритих змін не знайдено!'); return; }

            const blob = await res.blob();
            const url = window.URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = `Звіт_виробництва_${reportDate}.xlsx`;
            document.body.appendChild(link);
            link.click();
            link.remove();
            window.URL.revokeObjectURL(url);
        } catch (error) {
            alert("Помилка з'єднання з сервером");
        } finally {
            setIsDownloading(false);
        }
    };

    const handleLogout = async () => {
        if (!logoutConfirm) {
            setLogoutConfirm(true);
            setTimeout(() => setLogoutConfirm(false), 3000);
            return;
        }
        try {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
        } finally {
            clearAuth();
        }
    };

    const filtered = useMemo(() => {
        const safeSearch = search.trim().toLowerCase();
        if (!safeSearch) return leaderboard;
        return leaderboard.filter(w => {
            const safeName = String(w.full_name || '').toLowerCase();
            const safeCode = String(w.unique_code || '').toLowerCase();
            return safeName.includes(safeSearch) || safeCode.includes(safeSearch);
        });
    }, [leaderboard, search]);

    return (
        <div className="flex flex-col w-full min-h-screen bg-[#09090b] animate-fade-in">
            {/* Header */}
            <div className="text-center mb-10">
                <p className="text-sm text-[#a1a1aa] font-black uppercase tracking-widest mb-3">Панель керування</p>
                <h1 className="text-4xl font-black text-white uppercase mb-4 leading-tight">{workerName}</h1>
                <div className="inline-flex items-center bg-[#18181b] border-2 border-[#3f3f46] px-5 py-2.5 rounded-full">
                    <span className="text-red-500 font-black text-sm tracking-widest uppercase">
                        {role === 'sub_admin' ? `SUB ADMIN (ID: ${workerNumber})` : 'SUPER ADMIN'}
                    </span>
                </div>
            </div>

            {/* Search */}
            <div className="mb-8 w-full">
                <Input
                    placeholder="Пошук (ім'я або ID)..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
            </div>

            {/* Workers List */}
            <div className="flex flex-col gap-5 flex-grow w-full mb-10">
                {isLoading ? (
                    <div className="text-center text-[#a1a1aa] font-bold py-10 uppercase tracking-widest animate-pulse">
                        Завантаження...
                    </div>
                ) : filtered.length > 0 ? (
                    filtered.map(w => (
                        <div key={w.id} className="bg-[#18181b] p-6 rounded-[24px] border border-[#3f3f46] flex flex-col gap-5 shadow-lg w-full">

                            <div className="flex flex-col gap-1.5">
                                <h2 className="text-white font-black text-xl uppercase tracking-wide leading-tight">
                                    {w.full_name}
                                </h2>
                                <div className="text-[#a1a1aa] text-sm font-bold flex items-center gap-2">
                                    <span>ID: {w.unique_code}</span>
                                    <span className="text-[#3f3f46]">|</span>
                                    <span>Друк: <span className="text-[#eab308]">{w.today_total} шт.</span></span>
                                </div>
                            </div>

                            <div className="flex gap-3 items-stretch w-full">
                                <select
                                    value={w.specialization || ''}
                                    onChange={(e) => {
                                        const newVal = e.target.value;
                                        handleFieldChange(w.id, 'specialization', newVal);
                                        saveWorkerData(w.id, 'specialization', newVal);
                                    }}
                                    className={`flex-1 w-full px-4 py-3 rounded-2xl outline-none font-bold text-base border transition-colors cursor-pointer appearance-none
                                        ${w.specialization ? 'bg-[#121214] text-[#10b981] border-[#10b981]/50' : 'bg-[#27272a] text-[#a1a1aa] border-[#3f3f46]'}
                                    `}
                                >
                                    {SPECIALIZATIONS.map(spec => (
                                        <option key={spec.value} value={spec.value} className="bg-[#18181b] text-white">
                                            {spec.label}
                                        </option>
                                    ))}
                                </select>

                                <Button size="sm" className="w-auto px-6 h-auto rounded-2xl" onClick={() => onPrintClick(w.unique_code)}>
                                    🖨️ Друк
                                </Button>
                            </div>

                            {/* Financial Block (Super Admin Only) */}
                            {role === 'super_admin' && (
                                <div className="bg-[#09090b] rounded-2xl p-5 border border-[#27272a] mt-2">
                                    <div className="text-[#10b981] text-xs font-black uppercase tracking-widest mb-4">
                                        💳 Персональні ставки (грн)
                                    </div>
                                    <div className="grid grid-cols-2 gap-4">
                                        {[
                                            { label: 'Погодинна (1 год)', field: 'hourly_rate' },
                                            { label: 'Пайка (1 шт)', field: 'rate_solder' },
                                            { label: 'Сварка (1 шт)', field: 'rate_weld' },
                                            { label: 'Збірка (1 шт)', field: 'rate_assemble' }
                                        ].map(item => (
                                            <div key={item.field} className="flex flex-col gap-1.5">
                                                <span className="text-[0.7rem] text-[#a1a1aa] font-black uppercase tracking-wider pl-2">
                                                    {item.label}
                                                </span>
                                                <input
                                                    type="number"
                                                    value={w[item.field as keyof WorkerStats]}
                                                    onChange={e => handleFieldChange(w.id, item.field as keyof WorkerStats, e.target.value)}
                                                    onBlur={() => saveWorkerData(w.id)}
                                                    className="w-full bg-[#18181b] text-white border border-[#3f3f46] rounded-xl px-4 py-3 text-base font-bold outline-none focus:border-[#10b981] transition-colors"
                                                />
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </div>
                    ))
                ) : (
                    <div className="text-center text-[#a1a1aa] font-bold py-10 uppercase tracking-widest">
                        Співробітників не знайдено
                    </div>
                )}
            </div>

            {/* Global Analytics Section */}
            {role === 'super_admin' && (
                <div className="bg-[#18181b] p-8 rounded-[24px] border border-[#eab308]/50 shadow-[0_15px_30px_rgba(234,179,8,0.05)] w-full mb-10 flex flex-col gap-6">
                    <div className="text-center">
                        <h2 className="text-xl text-[#eab308] uppercase font-black tracking-widest mb-2">
                            📊 Глобальна Аналітика
                        </h2>
                        <p className="text-[#a1a1aa] text-sm font-bold">
                            Вивантаження зведеного звіту.
                        </p>
                    </div>

                    <div className="flex flex-col gap-4">
                        <input
                            type="date"
                            value={reportDate}
                            onChange={(e) => setReportDate(e.target.value)}
                            className="w-full px-6 py-4 rounded-full bg-[#09090b] text-white border border-[#3f3f46] text-lg font-bold outline-none focus:border-[#eab308] text-center uppercase tracking-wider"
                        />
                        <Button variant="success" onClick={downloadExcelReport} isLoading={isDownloading}>
                            Завантажити EXCEL
                        </Button>
                    </div>
                </div>
            )}

            {/* Footer Buttons */}
            <div className="flex flex-col items-center w-full gap-4 pt-4 pb-2 mt-auto">
                <Button variant="outline" className="border-[#3f3f46] text-[#eab308] hover:border-[#eab308]" onClick={() => onPrintClick()}>
                    🖨️ Друкувати для себе
                </Button>

                <Button
                    variant="ghost"
                    className={logoutConfirm ? "bg-red-500/10 text-red-500" : "text-[#71717a]"}
                    onClick={handleLogout}
                >
                    {logoutConfirm ? '⚠️ ТОЧНО ВИЙТИ?' : '🚪 Вийти з профілю'}
                </Button>
            </div>
        </div>
    );
}