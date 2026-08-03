import { useState, useEffect, useMemo } from 'react';

interface WorkerStats {
    id: number;
    unique_code: string;
    full_name: string;
    specialization: string;
    today_total: number;
    // 🔥 ФІНАНСОВІ ПОЛЯ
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
    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);
    const [reportDate, setReportDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [isDownloading, setIsDownloading] = useState<boolean>(false);
    const [logoutConfirm, setLogoutConfirm] = useState(false);

    useEffect(() => {
        fetch('/api/v1/admin/leaderboard', {
            headers: { 'admin-code': workerNumber }
        })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') setLeaderboard(data.data);
            })
            .catch(err => console.error("Помилка завантаження:", err))
            .finally(() => setIsLoading(false));
    }, [workerNumber]);

    // 🔥 ЛОКАЛЬНА ЗМІНА ДАНИХ (щоб можна було друкувати цифри)
    const handleFieldChange = (workerId: number, field: string, value: string) => {
        setLeaderboard(prev => prev.map(w =>
            w.id === workerId ? { ...w, [field]: value } : w
        ));
    };

    // 🔥 ФІКС: Тепер ми можемо примусово передати нове значення, не чекаючи React
    const saveWorkerData = async (workerId: number, overrideField?: string, overrideValue?: string | number) => {
        const worker = leaderboard.find(w => w.id === workerId);
        if (!worker) return;

        const payload: any = {
            specialization: worker.specialization || '',
            hourly_rate: Number(worker.hourly_rate) || 0,
            rate_solder: Number(worker.rate_solder) || 0,
            rate_weld: Number(worker.rate_weld) || 0,
            rate_assemble: Number(worker.rate_assemble) || 0,
        };

        // Перебиваємо старі дані новими, якщо вони були передані
        if (overrideField) {
            payload[overrideField] = overrideValue;
        }

        try {
            await fetch(`/api/v1/admin/worker/${workerId}/specialization`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    'admin-code': workerNumber
                },
                body: JSON.stringify(payload)
            });
        } catch (error) {
            console.error("Не вдалося оновити дані");
        }
    };

    const downloadExcelReport = async () => {
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/admin/export/daily_shift?target_date=${reportDate}`, {
                headers: { 'admin-code': workerNumber }
            });
            if (res.status === 403) { alert('У вас немає прав!'); setIsDownloading(false); return; }
            if (!res.ok) { alert('Закритих змін не знайдено!'); setIsDownloading(false); return; }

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
            window.location.href = '/';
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
        <div className="dashboard-view admin-mode" style={{ display: 'flex', flexDirection: 'column', minHeight: '100vh', width: '100%', boxSizing: 'border-box' }}>

            <div className="dashboard-header">
                <p className="welcome-subtext">Панель керування</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="code-badge admin-badge">
                    {role === 'sub_admin' ? `SUB ADMIN (ID: ${workerNumber})` : 'SUPER ADMIN'}
                </div>
            </div>

            <div className="admin-controls">
                <input
                    className="mobile-input search-input"
                    placeholder="Пошук (ім'я або ID)..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    style={{ marginBottom: '20px' }}
                />
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '30px', flexGrow: 1, width: '100%' }}>
                {isLoading ? (
                    <div style={{ textAlign: 'center', color: '#a1a1aa', padding: '20px' }}>Завантаження...</div>
                ) : filtered.length > 0 ? (
                    filtered.map(w => (
                        <div key={w.id} style={{ background: '#18181b', padding: '20px', borderRadius: '20px', border: '1px solid #3f3f46', display: 'flex', flexDirection: 'column', gap: '16px', boxShadow: '0 4px 6px rgba(0,0,0,0.1)', boxSizing: 'border-box', width: '100%' }}>

                            <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                                <div style={{ color: '#fff', fontWeight: 900, fontSize: '1.25rem', textTransform: 'uppercase', lineHeight: '1.3', letterSpacing: '0.5px' }}>
                                    {w.full_name}
                                </div>
                                <div style={{ color: '#a1a1aa', fontSize: '0.95rem', fontWeight: 'bold', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <span>ID: {w.unique_code}</span>
                                    <span style={{ color: '#3f3f46' }}>|</span>
                                    <span>Друк: <span style={{ color: '#eab308' }}>{w.today_total} шт.</span></span>
                                </div>
                            </div>

                            <div style={{ display: 'flex', gap: '12px', alignItems: 'stretch', width: '100%' }}>
                                <select
                                    value={w.specialization || ''}
                                    onChange={(e) => {
                                        const newVal = e.target.value;
                                        handleFieldChange(w.id, 'specialization', newVal);
                                        // 🔥 Відправляємо нове значення МИТТЄВО, не чекаючи State!
                                        saveWorkerData(w.id, 'specialization', newVal);
                                    }}
                                    style={{
                                        flex: 1, minWidth: 0, padding: '12px 10px', borderRadius: '12px',
                                        background: '#27272a', color: w.specialization ? '#10b981' : '#a1a1aa',
                                        border: `1px solid ${w.specialization ? '#10b981' : '#3f3f46'}`,
                                        outline: 'none', fontSize: '1.1rem', fontWeight: 'bold', appearance: 'none',
                                    }}
                                >
                                    {SPECIALIZATIONS.map(spec => (
                                        <option key={spec.value} value={spec.value}>{spec.label}</option>
                                    ))}
                                </select>

                                <button
                                    onClick={() => onPrintClick(w.unique_code)}
                                    style={{
                                        flexShrink: 0, background: '#eab308', color: '#000', border: 'none',
                                        borderRadius: '12px', padding: '0 16px', fontWeight: '900', fontSize: '1.1rem', cursor: 'pointer',
                                    }}
                                >
                                    🖨️ ДРУК
                                </button>
                            </div>

                            {/* 🔥 ФІНАНСОВИЙ БЛОК (тільки для супер-адміна, щоб бригадири не бачили ЗП) */}
                            {role === 'super_admin' && (
                                <div style={{ background: '#09090b', borderRadius: '12px', padding: '15px', border: '1px solid #27272a', marginTop: '5px' }}>
                                    <div style={{ color: '#10b981', fontSize: '0.9rem', fontWeight: '900', textTransform: 'uppercase', marginBottom: '10px', letterSpacing: '1px' }}>💳 Персональні ставки (грн)</div>
                                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px' }}>

                                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                            <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>Погодинна (за 1 год)</span>
                                            <input
                                                type="number" value={w.hourly_rate}
                                                onChange={e => handleFieldChange(w.id, 'hourly_rate', e.target.value)}
                                                onBlur={() => saveWorkerData(w.id)}
                                                className="mobile-input" style={{ padding: '10px', fontSize: '1rem', borderRadius: '8px' }}
                                            />
                                        </div>

                                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                            <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>Пайка (за 1 шт)</span>
                                            <input
                                                type="number" value={w.rate_solder}
                                                onChange={e => handleFieldChange(w.id, 'rate_solder', e.target.value)}
                                                onBlur={() => saveWorkerData(w.id)}
                                                className="mobile-input" style={{ padding: '10px', fontSize: '1rem', borderRadius: '8px' }}
                                            />
                                        </div>

                                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                            <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>Сварка (за 1 шт)</span>
                                            <input
                                                type="number" value={w.rate_weld}
                                                onChange={e => handleFieldChange(w.id, 'rate_weld', e.target.value)}
                                                onBlur={() => saveWorkerData(w.id)}
                                                className="mobile-input" style={{ padding: '10px', fontSize: '1rem', borderRadius: '8px' }}
                                            />
                                        </div>

                                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                                            <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>Збірка (за 1 шт)</span>
                                            <input
                                                type="number" value={w.rate_assemble}
                                                onChange={e => handleFieldChange(w.id, 'rate_assemble', e.target.value)}
                                                onBlur={() => saveWorkerData(w.id)}
                                                className="mobile-input" style={{ padding: '10px', fontSize: '1rem', borderRadius: '8px' }}
                                            />
                                        </div>

                                    </div>
                                </div>
                            )}
                        </div>
                    ))
                ) : (
                    <div style={{ textAlign: 'center', color: '#a1a1aa', padding: '20px' }}>Співробітників не знайдено</div>
                )}
            </div>

            {role === 'super_admin' && (
                <div style={{ background: '#18181b', padding: '30px 20px', borderRadius: '24px', border: '2px solid #eab308', width: '100%', boxSizing: 'border-box', boxShadow: '0 15px 30px rgba(234, 179, 8, 0.1)', marginBottom: '30px' }}>
                    <h2 style={{ fontSize: '1.4rem', color: '#eab308', marginBottom: '10px', marginTop: 0, textTransform: 'uppercase', fontWeight: '900', letterSpacing: '1px', textAlign: 'center' }}>
                        📊 Глобальна Аналітика
                    </h2>
                    <p style={{ color: '#a1a1aa', fontSize: '1rem', marginBottom: '25px', textAlign: 'center' }}>Вивантаження зведеного звіту.</p>
                    <div style={{ display: 'flex', gap: '15px', flexDirection: 'column' }}>
                        <input type="date" value={reportDate} onChange={(e) => setReportDate(e.target.value)} style={{ width: '100%', padding: '18px', borderRadius: '12px', border: '1px solid #3f3f46', background: '#09090b', color: '#fff', fontSize: '1.2rem', outline: 'none', boxSizing: 'border-box', textAlign: 'center' }} />
                        <button onClick={downloadExcelReport} disabled={isDownloading} style={{ width: '100%', padding: '20px', borderRadius: '12px', background: isDownloading ? '#3f3f46' : '#eab308', color: isDownloading ? '#a1a1aa' : '#000', border: 'none', fontSize: '1.2rem', fontWeight: '900', cursor: isDownloading ? 'not-allowed' : 'pointer' }}>
                            {isDownloading ? '⏳ ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}
                        </button>
                    </div>
                </div>
            )}

            <div style={{ marginTop: 'auto', display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%', paddingBottom: '10px', paddingTop: '30px' }}>
                <button
                    onClick={() => onPrintClick()}
                    style={{
                        width: '100%', maxWidth: '400px', padding: '16px', borderRadius: '14px', background: '#18181b', color: '#eab308',
                        border: '1px solid #3f3f46', fontSize: '1.1rem', fontWeight: '800', textTransform: 'uppercase', cursor: 'pointer',
                        display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '10px'
                    }}
                >
                    🖨️ Друкувати для себе
                </button>

                <button
                    onClick={handleLogout}
                    style={{
                        marginTop: '25px', background: logoutConfirm ? 'rgba(239, 68, 68, 0.1)' : 'transparent',
                        color: logoutConfirm ? '#ef4444' : '#71717a', border: 'none', fontSize: '1rem',
                        fontWeight: '800', cursor: 'pointer', textTransform: 'uppercase', letterSpacing: '1px',
                        display: 'flex', alignItems: 'center', gap: '6px', padding: '10px 20px', borderRadius: '12px'
                    }}
                >
                    {logoutConfirm ? '⚠️ ТОЧНО ВИЙТИ?' : '🚪 Вийти з профілю'}
                </button>
            </div>
        </div>
    );
}