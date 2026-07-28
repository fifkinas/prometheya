import { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus, DirectorAnalytics, LiveAttendanceRow } from '@/api/director.api';
import { usePersistentState } from '@/hooks/usePersistentState';
import './DirectorDashboard.scss';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';

const ROLE_PRIORITY: Record<string, number> = {
    'director': 1, 'super_admin': 2, 'shift_supervisor': 3, 'sub_admin': 4,
    'group_leader': 5, 'product_engineer': 6, 'industrial_engineer': 7,
    'senior_solderer': 8, 'senior_welder': 9, 'solderer': 10,
    'welder': 11, 'assembler': 12, 'preparator': 13,
    'feeder': 14, 'packer': 15, 'handyman': 16, 'trainee': 17, 'student': 18
};

const SPECIALIZATIONS = [
    { value: '', label: 'Без посади' },
    { value: 'director', label: 'Директор' },
    { value: 'super_admin', label: 'Керівник' },
    { value: 'shift_supervisor', label: 'Керівник зміни' },
    { value: 'sub_admin', label: 'Бригадир' },
    { value: 'group_leader', label: 'Груп лідер' },
    { value: 'product_engineer', label: 'Продукт інженер' },
    { value: 'industrial_engineer', label: 'Індастріал інженер' },
    { value: 'senior_solderer', label: 'Старший пайщик' },
    { value: 'senior_welder', label: 'Старший сварщик' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'trainee', label: 'Стажер' },
    { value: 'student', label: 'Студент' }
];

const REASON_LABELS: Record<string, string> = {
    'sick': '🏥 Лікарняний',
    'vacation': '🌴 Відпустка',
    'personal': '🏠 За свій рахунок',
    'truancy': '🚫 Прогул'
};

const normalizeRoleKey = (dbVal: string | null | undefined) => {
    if (!dbVal) return '';
    const safeVal = dbVal.trim().toLowerCase();
    const foundByValue = SPECIALIZATIONS.find(s => s.value.toLowerCase() === safeVal);
    if (foundByValue) return foundByValue.value;
    const foundByLabel = SPECIALIZATIONS.find(s => s.label.toLowerCase() === safeVal);
    if (foundByLabel) return foundByLabel.value;
    return dbVal;
};

const getRoleLabel = (val: string | null | undefined) => {
    if (!val) return 'Без посади';
    const key = normalizeRoleKey(val);
    const spec = SPECIALIZATIONS.find(s => s.value === key);
    return spec ? spec.label : val;
};

const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

const shortenName = (fullName: string) => {
    if (!fullName) return '';
    const parts = fullName.trim().split(/\s+/);
    if (parts.length === 1) return parts[0];
    if (parts.length === 2) return `${parts[0]} ${parts[1]}`;
    return `${parts[0]} ${parts[1]} ${parts[2][0]}.`;
};

export default function DirectorDashboard() {
    const navigate = useNavigate();
    const [adminCode, setAdminCode] = useState<string | null>(null);
    const [isCheckingAuth, setIsCheckingAuth] = useState(true);
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [liveShifts, setLiveShifts] = useState<ShiftLiveStatus[]>([]);
    const [analytics, setAnalytics] = useState<DirectorAnalytics | null>(null);
    const [liveAttendance, setLiveAttendance] = useState<LiveAttendanceRow[]>([]);
    const [workers, setWorkers] = useState<any[]>([]);
    const [phasesData, setPhasesData] = useState<{ name: string; Кількість: number }[]>([]); // 🔥 Стейт для графіка

    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [onlyWithPersonalRate, setOnlyWithPersonalRate] = useState(false);

    const [selectedWorker, setSelectedWorker] = useState<any>(null);
    const [editData, setEditData] = useState<any>(null);
    const [showPersonalRates, setShowPersonalRates] = useState(false);
    const [modalError, setModalError] = useState<string | null>(null);

    // Система Оповіщень
    const [broadcastText, setBroadcastText] = useState('');
    const [isBroadcasting, setIsBroadcasting] = useState(false);

    const [overrideData, setOverrideData] = useState<{att_id: number, is_present: boolean, hours: number, minutes: number, absence_reason: string} | null>(null);
    const [isOverriding, setIsOverriding] = useState(false);

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [isDownloading, setIsDownloading] = useState(false);
    const [salaryError, setSalaryError] = useState<string | null>(null);

    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    useEffect(() => {
        fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && data.role === 'super_admin') {
                    if (!data.has_tg) {
                        if (window.confirm("⛔ У доступі відмовлено: Профіль Директора ОБОВ'ЯЗКОВО має бути прив'язаний до Telegram.\n\nБажаєте відкрити бота для швидкої прив'язки?")) {
                            window.location.href = "https://t.me/prometeya_auth_Bot";
                        } else {
                            navigate('/');
                        }
                        return;
                    }
                    setAdminCode(data.worker_id);
                } else {
                    navigate('/');
                }
            })
            .catch(() => navigate('/'))
            .finally(() => setIsCheckingAuth(false));
    }, [navigate]);

    const loadData = useCallback(async () => {
        if (!adminCode) return;
        try {
            // 🔥 Завантажуємо дані паралельно, включаючи новий ендпоінт для графіка
            const [shiftsRes, analyticsRes, attRes, workersRes, phasesRes] = await Promise.all([
                directorApi.getLiveShifts(adminCode),
                directorApi.getAnalytics(adminCode),
                fetch(`/api/v1/director/shifts/live-attendance?date=${attDate}`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                fetch(`/api/v1/admin/leaderboard`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                directorApi.getPhasesAnalytics ? directorApi.getPhasesAnalytics(adminCode).catch(() => ({ status: 'error', data: [] })) : Promise.resolve({status: 'error', data: []}) // Захист, якщо API ще не оновлено
            ]);

            if (shiftsRes.status === 'success') setLiveShifts(shiftsRes.data);
            if (analyticsRes.status === 'success') setAnalytics(analyticsRes);
            if (attRes.status === 'success') setLiveAttendance(attRes.data || []);
            if (workersRes.status === 'success') setWorkers(workersRes.data || []);
            if (phasesRes.status === 'success') setPhasesData(phasesRes.data || []);

            setError(null);
        } catch (e) {
            setError("Втрачено зв'язок із сервером.");
        } finally {
            setIsLoading(false);
        }
    }, [adminCode, attDate]);

    useEffect(() => {
        if (adminCode) {
            setIsLoading(true);
            loadData();
            const interval = setInterval(loadData, 15000);
            return () => clearInterval(interval);
        }
    }, [adminCode, loadData]);

    const handleLogout = async () => {
        if (window.confirm("🚪 Вийти з профілю Директора?")) {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
            window.location.href = '/';
        }
    };

    const downloadSalaryReport = async () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) {
            setSalaryError("Оберіть початкову та кінцеву дати!");
            return;
        }
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/director/export/salary?start_date=${salaryStart}&end_date=${salaryEnd}&rate_high=${rateHigh}&rate_low=${rateLow}`, {
                headers: { 'admin-code': adminCode! }
            });

            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.detail || `Немає закритих змін саме за обрані дати (${salaryStart} — ${salaryEnd}).`);
            }

            const blob = await res.blob();
            const url = window.URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = `Salary_${salaryStart}_to_${salaryEnd}.xlsx`;
            document.body.appendChild(link);
            link.click();
            link.remove();
            setShowSalaryModal(false);
        } catch (e: any) {
            setSalaryError(`❌ Помилка: ${e.message}`);
        } finally {
            setIsDownloading(false);
        }
    };

    const saveRates = () => {
        setRateHigh(tempRateHigh);
        setRateLow(tempRateLow);
        setEditRates(false);
    };

    const openWorkerModal = (w: any) => {
        setModalError(null);
        setSelectedWorker(w);
        setEditData({ ...w, specialization: normalizeRoleKey(w.specialization) });
        setShowPersonalRates(false);

        const record = liveAttendance.find(la => la.worker_name === w.full_name);
        if (record && record.marks.length > 0) {
            const mainMark = record.marks[0];
            setOverrideData({
                att_id: mainMark.att_id,
                is_present: mainMark.is_present,
                hours: mainMark.hours,
                minutes: mainMark.minutes,
                absence_reason: mainMark.absence_reason || ''
            });
        } else {
            setOverrideData(null);
        }
    };

    const handleSaveWorker = async () => {
        setModalError(null);
        try {
            const res = await fetch(`/api/v1/admin/worker/${editData.id}/specialization`, {
                method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({
                    unique_code: editData.unique_code,
                    specialization: editData.specialization || '',
                    hourly_rate: editData.hourly_rate || 0,
                    rate_solder: editData.rate_solder || 0,
                    rate_weld: editData.rate_weld || 0,
                    rate_assemble: editData.rate_assemble || 0,
                    is_hidden: editData.is_hidden || false
                })
            });
            if (res.ok) {
                setSelectedWorker(null);
                loadData();
            } else {
                const errData = await res.json();
                setModalError(`❌ Помилка: ${errData.detail}`);
            }
        } catch (e) { setModalError("Помилка з'єднання з сервером"); }
    };

    const handleDeleteWorker = async () => {
        setModalError(null);
        if (selectedWorker.system_role === 'super_admin') {
            setModalError("🛡️ Системна відмова: Неможливо видалити Творця.");
            return;
        }
        if (!window.confirm(`⚠️ ВИ ВПЕВНЕНІ? Ви назавжди видалите працівника ${selectedWorker.full_name}?`)) return;

        try {
            const res = await fetch(`/api/v1/admin/worker/${selectedWorker.id}`, { method: 'DELETE', headers: { 'admin-code': adminCode! } });
            if (res.ok) {
                setSelectedWorker(null);
                loadData();
            } else {
                setModalError('❌ Помилка видалення!');
            }
        } catch (e) { setModalError('❌ Помилка сервера'); }
    };

    const handleOverrideSubmit = async () => {
        if (!overrideData || !adminCode) return;

        if (!overrideData.att_id) {
            setModalError("❌ Критична помилка: Бекенд не віддав att_id. Перевірте оновлення сервера.");
            return;
        }

        setIsOverriding(true);
        setModalError(null);

        try {
            await directorApi.overrideAttendance(adminCode, overrideData.att_id, {
                is_present: overrideData.is_present,
                hours: overrideData.hours,
                minutes: overrideData.minutes,
                absence_reason: overrideData.absence_reason || ""
            });
            alert("✅ Табель успішно перезаписано!");
            loadData();
            setSelectedWorker(null);
        } catch (e: any) {
            const errDetail = e.data?.detail;
            if (Array.isArray(errDetail)) {
                setModalError("❌ Помилка валідації на сервері (422).");
            } else {
                setModalError(errDetail || "Помилка перезапису табеля. Перевірте з'єднання.");
            }
        } finally {
            setIsOverriding(false);
        }
    };

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) {
            alert('❌ Введіть текст повідомлення!');
            return;
        }

        const confirmMsg = target === 'telegram'
            ? "Відправити це повідомлення всім бригадирам у Telegram?"
            : "Оголосити це повідомлення через гучномовці в цеху?";

        if (!window.confirm(confirmMsg)) return;

        setIsBroadcasting(true);
        try {
            const res = await fetch('/api/v1/director/broadcast', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({ text: broadcastText, target })
            });
            const data = await res.json();
            if (res.ok) {
                alert(`✅ ${data.message}`);
                setBroadcastText('');
            } else {
                alert(`❌ Помилка: ${data.detail}`);
            }
        } catch (e) {
            alert("❌ Помилка з'єднання з сервером. Перевірте мережу.");
        } finally {
            setIsBroadcasting(false);
        }
    };

    const hiddenWorkers = useMemo(() => workers.filter(w => w.is_hidden), [workers]);

    const visibleLiveShifts = useMemo(() => {
        return liveShifts.filter(shift => !hiddenWorkers.some(hw => hw.id === shift.foreman_id));
    }, [liveShifts, hiddenWorkers]);

    const filteredActiveWorkers = useMemo(() => {
        let res = workers.filter(w => !w.is_hidden);

        if (searchQuery) {
            const query = searchQuery.toLowerCase();
            res = res.filter(w => w.full_name.toLowerCase().includes(query) || String(w.unique_code).includes(query));
        }
        if (selectedSpec) {
            res = res.filter(w => normalizeRoleKey(w.specialization) === selectedSpec);
        }
        if (onlyWithPersonalRate) {
            res = res.filter(w => w.hourly_rate > 0 || w.rate_solder > 0 || w.rate_weld > 0 || w.rate_assemble > 0);
        }

        return res.sort((a, b) => {
            const recordA = liveAttendance.find(la => la.worker_name === a.full_name);
            const recordB = liveAttendance.find(la => la.worker_name === b.full_name);
            const isMarkedA = recordA && recordA.marks.length > 0 ? 1 : 0;
            const isMarkedB = recordB && recordB.marks.length > 0 ? 1 : 0;

            if (isMarkedA !== isMarkedB) return isMarkedB - isMarkedA;

            const priorityA = ROLE_PRIORITY[normalizeRoleKey(a.specialization)] || 99;
            const priorityB = ROLE_PRIORITY[normalizeRoleKey(b.specialization)] || 99;
            if (priorityA !== priorityB) return priorityA - priorityB;

            return a.full_name.localeCompare(b.full_name);
        });
    }, [workers, searchQuery, selectedSpec, onlyWithPersonalRate, liveAttendance]);

    const uniqueSpecsRaw = useMemo(() => Array.from(new Set(workers.map(w => normalizeRoleKey(w.specialization)).filter(Boolean))), [workers]);

    const getAttendanceStatus = (workerName: string) => {
        const record = liveAttendance.find(la => la.worker_name === workerName);
        if (!record || record.marks.length === 0) {
            return { badge: <span className="badge neutral">⏳ ОЧІКУВАННЯ</span>, marker: null };
        }
        if (record.has_conflict) {
            return { badge: <span className="badge error">⚠️ КОНФЛІКТ</span>, marker: 'Декілька бригадирів' };
        }

        const mark = record.marks[0];
        const now = new Date();
        const currentHour = now.getHours();
        const currentMinute = now.getMinutes();
        const isPast1730 = currentHour > 17 || (currentHour === 17 && currentMinute >= 30);
        const isStandardTime = mark.hours === 9 && mark.minutes === 0;

        let badge;
        if (!mark.is_present) {
            if (mark.absence_reason) {
                badge = <span className="badge" style={{background: 'rgba(59, 130, 246, 0.15)', color: '#60a5fa'}}>{REASON_LABELS[mark.absence_reason] || 'ВІДСУТНІЙ'}</span>;
            } else {
                badge = <span className="badge error">ВІДСУТНІЙ</span>;
            }
        } else {
            const timeStr = formatTime(mark.hours, mark.minutes);
            if (!isStandardTime) {
                badge = <span className="badge warning" style={{color: '#fff', background: '#f59e0b'}}>{timeStr}</span>;
            } else if (isPast1730) {
                badge = <span className="badge success">{timeStr}</span>;
            } else {
                badge = <span className="badge success">ПРИСУТНІЙ</span>;
            }
        }

        return { badge, marker: mark.foreman };
    };

    const activeAttRecord = selectedWorker ? liveAttendance.find(la => la.worker_name === selectedWorker.full_name) : null;
    const activeShiftStat = selectedWorker ? liveShifts.find(s => s.foreman_id === selectedWorker.id) : null;

    if (isCheckingAuth || isLoading) return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;

    return (
        <div className="director-container">

            {/* МОДАЛКА ЗАРПЛАТИ */}
            {showSalaryModal && (
                <div className="modal-overlay" onClick={() => setShowSalaryModal(false)}>
                    <div className="modal-content" style={{textAlign: 'center', border: '1px solid #10b981'}} onClick={e => e.stopPropagation()}>
                        <div style={{ fontSize: '3rem', marginBottom: '10px' }}>💰</div>
                        <h2 style={{ color: '#fff', marginTop: 0, textTransform: 'uppercase' }}>Розрахунок ЗП</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '0.9rem' }}>Використовуються глобальні ставки ({rateHigh}₴ / {rateLow}₴)</p>

                        {salaryError && (
                            <div style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', padding: '12px', borderRadius: '8px', marginBottom: '20px', fontWeight: 'bold', fontSize: '0.9rem', border: '1px solid rgba(239, 68, 68, 0.3)' }}>
                                {salaryError}
                            </div>
                        )}

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '25px' }}>
                            <div style={{ textAlign: 'left' }}>
                                <span className="modal-label">ПОЧАТКОВА ДАТА:</span>
                                <input type="date" className="modal-input" value={salaryStart} onChange={e => { setSalaryStart(e.target.value); setSalaryError(null); }} />
                            </div>
                            <div style={{ textAlign: 'left' }}>
                                <span className="modal-label">КІНЦЕВА ДАТА:</span>
                                <input type="date" className="modal-input" value={salaryEnd} onChange={e => { setSalaryEnd(e.target.value); setSalaryError(null); }} />
                            </div>
                        </div>
                        <button onClick={downloadSalaryReport} disabled={isDownloading} className="action-btn" style={{ background: '#10b981', width: '100%', padding: '15px', marginBottom: '10px' }}>
                            {isDownloading ? '⏳ ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}
                        </button>
                        <button onClick={() => setShowSalaryModal(false)} className="action-btn" style={{ background: 'transparent', color: '#a1a1aa', width: '100%' }}>Скасувати</button>
                    </div>
                </div>
            )}

            {/* МОДАЛКА ДОСЬЄ ПРАЦІВНИКА */}
            {selectedWorker && editData && (
                <div className="modal-overlay" onClick={() => setSelectedWorker(null)}>
                    <div className="modal-content" onClick={e => e.stopPropagation()} style={{maxHeight: '90vh', overflowY: 'auto'}}>

                        {modalError && (
                            <div style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', padding: '12px', borderRadius: '8px', marginBottom: '15px', fontWeight: 'bold', fontSize: '0.9rem', border: '1px solid rgba(239, 68, 68, 0.3)' }}>
                                {modalError}
                            </div>
                        )}

                        <h2 style={{ margin: '0 0 15px 0', fontSize: '1.2rem', color: '#fff', display: 'flex', justifyContent: 'space-between' }}>
                            <span>🕵️‍♂️ ДОСЬЄ: {shortenName(selectedWorker.full_name)}</span>
                            <span style={{cursor: 'pointer', color: '#71717a'}} onClick={() => setSelectedWorker(null)}>✕</span>
                        </h2>

                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginBottom: '15px' }}>
                            <div>
                                <span className="modal-label">ID-код <span style={{color:'#eab308'}}>✎</span></span>
                                <input className="modal-input" style={{borderColor: '#eab308', color: '#eab308', fontWeight: '900'}} value={editData.unique_code} onChange={e => setEditData({...editData, unique_code: e.target.value})} />
                            </div>
                            <div>
                                <span className="modal-label">Посада</span>
                                <select className="modal-input" value={editData.specialization || ''} onChange={e => setEditData({...editData, specialization: e.target.value})}>
                                    {SPECIALIZATIONS.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
                                    {!SPECIALIZATIONS.find(s => s.value === editData.specialization) && editData.specialization && (
                                        <option value={editData.specialization}>{editData.specialization}</option>
                                    )}
                                </select>
                            </div>
                        </div>

                        <div style={{ background: '#18181b', padding: '12px', borderRadius: '10px', marginBottom: '15px', border: '1px solid #27272a' }}>
                            <span className="modal-label" style={{color: '#60a5fa'}}>📋 Історія відміток (Сьогодні)</span>
                            {activeAttRecord && activeAttRecord.marks.length > 0 ? (
                                <div style={{display: 'flex', flexDirection: 'column', gap: '8px'}}>
                                    {activeAttRecord.marks.map((m: any, i: number) => {
                                        const badgeStyle = m.is_present ? { color: '#10b981', text: `Є (${formatTime(m.hours, m.minutes)})` }
                                            : { color: m.absence_reason ? '#60a5fa' : '#ef4444', text: m.absence_reason ? REASON_LABELS[m.absence_reason] : 'Відсутній' };

                                        return (
                                            <div key={i} style={{ display: 'flex', justifyContent: 'space-between', background: '#09090b', padding: '8px 12px', borderRadius: '8px', borderLeft: `3px solid ${badgeStyle.color}` }}>
                                                <span style={{color: '#a1a1aa', fontSize: '0.85rem'}}>{shortenName(m.foreman)}</span>
                                                <span style={{color: badgeStyle.color, fontWeight: 'bold', fontSize: '0.85rem'}}>
                                                    {badgeStyle.text}
                                                </span>
                                            </div>
                                        );
                                    })}
                                </div>
                            ) : (
                                <div style={{color: '#71717a', fontSize: '0.85rem', fontStyle: 'italic'}}>Ніхто з бригадирів ще не відмітив працівника.</div>
                            )}
                        </div>

                        {overrideData && (
                            <div style={{ background: 'rgba(234, 179, 8, 0.05)', padding: '15px', borderRadius: '10px', marginBottom: '15px', border: '1px solid rgba(234, 179, 8, 0.3)' }}>
                                <span className="modal-label" style={{color: '#eab308'}}>🔧 Корекція явки (Директор)</span>

                                <div style={{ display: 'flex', gap: '10px', marginBottom: '10px' }}>
                                    <button
                                        className="action-btn"
                                        style={{ flex: 1, background: overrideData.is_present ? '#10b981' : '#27272a', opacity: overrideData.is_present ? 1 : 0.6 }}
                                        onClick={() => setOverrideData({...overrideData, is_present: true, absence_reason: ''})}
                                    >Присутній</button>
                                    <button
                                        className="action-btn"
                                        style={{ flex: 1, background: !overrideData.is_present ? '#ef4444' : '#27272a', opacity: !overrideData.is_present ? 1 : 0.6 }}
                                        onClick={() => setOverrideData({...overrideData, is_present: false, hours: 0, minutes: 0})}
                                    >Відсутній</button>
                                </div>

                                {overrideData.is_present ? (
                                    <div style={{ display: 'flex', gap: '10px' }}>
                                        <div style={{flex: 1}}><small style={{color:'#a1a1aa', fontWeight: 'bold'}}>Годин:</small> <input type="number" className="modal-input" value={overrideData.hours === 0 ? '' : overrideData.hours} onChange={e => setOverrideData({...overrideData, hours: Number(e.target.value)})} /></div>
                                        <div style={{flex: 1}}><small style={{color:'#a1a1aa', fontWeight: 'bold'}}>Хвилин:</small> <input type="number" className="modal-input" value={overrideData.minutes === 0 ? '' : overrideData.minutes} onChange={e => setOverrideData({...overrideData, minutes: Number(e.target.value)})} /></div>
                                    </div>
                                ) : (
                                    <div style={{ marginTop: '10px' }}>
                                        <small style={{color:'#a1a1aa', display: 'block', marginBottom: '5px', fontWeight: 'bold'}}>Причина відсутності:</small>
                                        <select className="modal-input" value={overrideData.absence_reason} onChange={e => setOverrideData({...overrideData, absence_reason: e.target.value})}>
                                            <option value="">Не вказано (Просто відсутній)</option>
                                            <option value="sick">{REASON_LABELS['sick']}</option>
                                            <option value="vacation">{REASON_LABELS['vacation']}</option>
                                            <option value="personal">{REASON_LABELS['personal']}</option>
                                            <option value="truancy">{REASON_LABELS['truancy']}</option>
                                        </select>
                                    </div>
                                )}

                                <button
                                    className="action-btn"
                                    style={{ width: '100%', marginTop: '15px', background: 'transparent', border: '1px solid #eab308', color: '#eab308' }}
                                    onClick={handleOverrideSubmit}
                                    disabled={isOverriding}
                                >
                                    {isOverriding ? '⏳ ЗАПИС...' : 'ПЕРЕЗАПИСАТИ ТАБЕЛЬ'}
                                </button>
                            </div>
                        )}

                        {(selectedWorker.system_role === 'sub_admin' || selectedWorker.system_role === 'super_admin' || selectedWorker.system_role === 'shift_supervisor') && (
                            <div style={{ background: 'rgba(59,130,246,0.1)', padding: '12px', borderRadius: '8px', marginBottom: '15px', fontSize: '0.9rem', border: '1px solid rgba(59,130,246,0.2)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                <div>
                                    <strong style={{color:'#60a5fa'}}>СТАТУС ЗВІТУ СЬОГОДНІ:</strong><br/>
                                    {activeShiftStat?.status === 'closed' || activeShiftStat?.status === 'exported'
                                        ? <span style={{color: '#10b981', fontWeight: 'bold'}}>✅ Здано ({activeShiftStat.submitted_at})</span>
                                        : activeShiftStat?.status === 'draft' ? <span style={{color: '#eab308', fontWeight: 'bold'}}>✍️ Чернетка (Відкрито)</span>
                                            : <span style={{color: '#ef4444', fontWeight: 'bold'}}>🔴 Не починав</span>}
                                </div>
                                {activeShiftStat?.shift_id && activeShiftStat.status !== 'not_started' && (
                                    <button
                                        className="action-btn"
                                        style={{padding: '8px 12px', fontSize: '0.85rem'}}
                                        onClick={() => navigate(`/read-only-shift/${activeShiftStat.shift_id}`)}
                                    >
                                        👁️ ПЕРЕГЛЯНУТИ
                                    </button>
                                )}
                            </div>
                        )}

                        <div style={{ background: '#09090b', padding: '12px', borderRadius: '10px', marginBottom: '20px', border: '1px solid #27272a' }}>
                            <div
                                style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer', paddingBottom: showPersonalRates ? '10px' : '0', borderBottom: showPersonalRates ? '1px solid #27272a' : 'none', marginBottom: showPersonalRates ? '10px' : '0' }}
                                onClick={() => setShowPersonalRates(!showPersonalRates)}
                            >
                                <span className="modal-label" style={{color: '#eab308', margin: 0}}>💳 Персональні фінанси (грн)</span>
                                <span style={{color: '#a1a1aa', fontSize: '1.2rem'}}>{showPersonalRates ? '▲' : '▼'}</span>
                            </div>

                            {showPersonalRates && (
                                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px', animation: 'fadeIn 0.2s ease-out' }}>
                                    <div><small style={{color:'#71717a', fontWeight: 'bold'}}>Годинна ставка:</small> <input type="number" className="modal-input" value={editData.hourly_rate ?? 0} onChange={e => setEditData({...editData, hourly_rate: Number(e.target.value)})} /></div>
                                    <div><small style={{color:'#71717a', fontWeight: 'bold'}}>За 1 Пайку:</small> <input type="number" className="modal-input" value={editData.rate_solder ?? 0} onChange={e => setEditData({...editData, rate_solder: Number(e.target.value)})} /></div>
                                    <div><small style={{color:'#71717a', fontWeight: 'bold'}}>За 1 Сварку:</small> <input type="number" className="modal-input" value={editData.rate_weld ?? 0} onChange={e => setEditData({...editData, rate_weld: Number(e.target.value)})} /></div>
                                    <div><small style={{color:'#71717a', fontWeight: 'bold'}}>За 1 Збірку:</small> <input type="number" className="modal-input" value={editData.rate_assemble ?? 0} onChange={e => setEditData({...editData, rate_assemble: Number(e.target.value)})} /></div>
                                </div>
                            )}
                        </div>

                        <label style={{ display: 'flex', alignItems: 'center', gap: '12px', background: '#27272a', padding: '12px', borderRadius: '10px', cursor: 'pointer', marginBottom: '25px', transition: '0.2s' }}>
                            <input type="checkbox" checked={editData.is_hidden} onChange={e => setEditData({...editData, is_hidden: e.target.checked})} style={{ width: '22px', height: '22px', accentColor: '#eab308' }}/>
                            <div style={{display: 'flex', flexDirection: 'column'}}>
                                <span style={{ fontSize: '0.95rem', color: '#fff', fontWeight: 'bold' }}>👁️‍🗨️ Стелс-режим</span>
                                <span style={{ fontSize: '0.75rem', color: '#a1a1aa' }}>Сховати людину з табелів бригадирів</span>
                            </div>
                        </label>

                        <div style={{ display: 'flex', gap: '10px' }}>
                            <button className="action-btn" style={{flex: 1, background: '#10b981', padding: '14px', fontSize: '1rem'}} onClick={handleSaveWorker}>💾 ЗБЕРЕГТИ ДАНІ</button>
                            <button className="action-btn" disabled={selectedWorker.system_role === 'super_admin'} style={{background: selectedWorker.system_role === 'super_admin' ? '#3f3f46' : '#ef4444', padding: '14px', fontSize: '1rem'}} onClick={handleDeleteWorker}>
                                {selectedWorker.system_role === 'super_admin' ? '🛡️ ТВОРЕЦЬ' : '🗑️'}
                            </button>
                        </div>
                    </div>
                </div>
            )}

            <header className="director-header">
                <div className="title-block">
                    <h1>КОМАНДНИЙ ЦЕНТР</h1>
                </div>
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
                    <button className="nav-btn" style={{ borderColor: '#10b981', color: '#10b981' }} onClick={() => setShowSalaryModal(true)}>💰 Калькулятор ЗП</button>
                    <button className="nav-btn" onClick={handleLogout}>🚪 Вийти з профілю</button>
                </div>
            </header>

            {error && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ {error}</div>}

            <section className="metrics-grid">
                <div className="metric-card">
                    <span className="metric-title">Друк Сьогодні</span>
                    <h2 className="metric-value today">{analytics?.global_trends.today || 0}<span>шт.</span></h2>
                </div>
                <div className="metric-card">
                    <span className="metric-title">За останні 3 дні</span>
                    <h2 className="metric-value days3">{analytics?.global_trends.last_3_days || 0}<span>шт.</span></h2>
                </div>
                <div className="metric-card">
                    <span className="metric-title">За Тиждень (7 дн)</span>
                    <h2 className="metric-value days7">{analytics?.global_trends.last_7_days || 0}<span>шт.</span></h2>
                </div>
            </section>

            {/* 🔥 ГРАФІК ПРОДУКТИВНОСТІ ПО ФАЗАХ ДНЯ */}
            <div className="panel" style={{ marginBottom: '25px' }}>
                <h2 className="panel-title" style={{ color: '#eab308' }}>
                    📈 Динаміка виробництва по фазах (Сьогодні)
                </h2>
                <div style={{ width: '100%', height: 260, marginTop: '15px' }}>
                    <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={phasesData}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#27272a" vertical={false} />
                            <XAxis dataKey="name" stroke="#a1a1aa" fontSize={12} tickLine={false} axisLine={false} />
                            <YAxis stroke="#a1a1aa" fontSize={12} tickLine={false} axisLine={false} />
                            <Tooltip
                                contentStyle={{ backgroundColor: '#18181b', borderColor: '#3f3f46', borderRadius: '10px', color: '#fff' }}
                                itemStyle={{ color: '#eab308', fontWeight: 'bold' }}
                                cursor={{fill: '#27272a'}}
                            />
                            <Bar dataKey="Кількість" fill="#eab308" radius={[8, 8, 0, 0]} maxBarSize={60} />
                        </BarChart>
                    </ResponsiveContainer>
                </div>
            </div>

            <div className="dense-grid">
                <div className="panel">
                    <h2 className="panel-title">📋 СТАТУСИ БРИГАДИРІВ</h2>
                    <div className="shift-list">
                        {visibleLiveShifts.map((shift) => (
                            <div key={shift.foreman_id} className="dense-item">
                                <div>
                                    <div className="name">{shortenName(shift.foreman_name)}</div>
                                    <div className="subtext">{shift.submitted_at !== '-' ? `Оновлено: ${shift.submitted_at}` : 'Оновлень немає'}</div>
                                </div>
                                <div>
                                    {shift.status === 'closed' || shift.status === 'exported' ? <span className="badge success">✅ Здано</span> :
                                        shift.status === 'draft' ? <span className="badge warning">✍️ Чернетка (Відкрито)</span> :
                                            <span className="badge neutral">🔴 Не починав</span>}

                                    {shift.shift_id && shift.status !== 'not_started' && <button className="action-btn" style={{marginLeft: '10px'}} onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}>👁️</button>}
                                </div>
                            </div>
                        ))}
                        {visibleLiveShifts.length === 0 && <div style={{color: '#71717a', textAlign: 'center', padding: '10px'}}>Немає бригадирів.</div>}
                    </div>
                </div>

                <div className="panel">
                    <h2 className="panel-title">🖨️ МАТРИЦЯ ДРУКУ (СЬОГОДНІ)</h2>
                    <div className="matrix-list">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? analytics.print_matrix.map((item: any, idx: number) => (
                            <div key={idx} className="dense-item" style={{flexDirection: 'column', alignItems: 'flex-start'}}>
                                <div style={{display:'flex', justifyContent:'space-between', width:'100%', marginBottom:'8px', borderBottom:'1px solid #18181b', paddingBottom:'5px'}}>
                                    <span style={{fontWeight:'900', color:'#60a5fa', textTransform: 'uppercase'}}>{shortenName(item.author)}</span>
                                    <span style={{color:'#eab308', fontWeight:'900'}}>{item.total_by_author} шт.</span>
                                </div>
                                <div style={{fontSize:'0.85rem', color:'#a1a1aa', paddingLeft:'10px', borderLeft:'2px solid #27272a', width: '100%', boxSizing: 'border-box'}}>
                                    {item.printed_for.map((t:any, i:number) => (
                                        <div key={i} style={{display: 'flex', justifyContent: 'space-between', padding: '2px 0'}}>
                                            <span>↳ для {shortenName(t.target)}</span>
                                            <span style={{color:'#fff', fontWeight: 'bold'}}>{t.amount}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )) : <div style={{ textAlign: 'center', color: '#71717a', padding: '10px' }}>Дані відсутні</div>}
                    </div>
                </div>
            </div>

            <div className="panel">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '15px', borderBottom: '1px solid #27272a', paddingBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>👥 ПЕРСОНАЛ ТА ЯВКА</h2>

                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', alignItems: 'center' }}>
                        <label style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#eab308', fontWeight: 'bold', fontSize: '0.85rem', cursor: 'pointer', marginRight: '10px' }}>
                            <input type="checkbox" checked={onlyWithPersonalRate} onChange={e => setOnlyWithPersonalRate(e.target.checked)} style={{accentColor: '#eab308', width: '18px', height: '18px'}}/>
                            💰 З перс. ставкою
                        </label>
                        <input type="date" value={attDate} onChange={e => setAttDate(e.target.value)} style={{ padding: '8px 12px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none', fontWeight: 'bold' }} />
                        <select value={selectedSpec} onChange={e => setSelectedSpec(e.target.value)} style={{ padding: '8px 12px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none', fontWeight: 'bold' }}>
                            <option value="">Всі посади</option>
                            {uniqueSpecsRaw.map((s: any) => <option key={s} value={s}>{getRoleLabel(s)}</option>)}
                        </select>
                        <input type="text" placeholder="Пошук (Ім'я, ID)..." value={searchQuery} onChange={e => setSearchQuery(e.target.value)} style={{ padding: '8px 12px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none' }} />
                    </div>
                </div>

                <div className="workers-grid">
                    {filteredActiveWorkers.length > 0 ? filteredActiveWorkers.map(w => {
                        const { badge, marker } = getAttendanceStatus(w.full_name);
                        return (
                            <div key={w.id} className="worker-card" onClick={() => openWorkerModal(w)}>
                                <div className="w-name" title={w.full_name}>{shortenName(w.full_name)}</div>

                                <div className="w-bottom">
                                    <div className="w-spec-wrapper">
                                        <span className="w-spec" title={getRoleLabel(w.specialization)}>
                                            {getRoleLabel(w.specialization)}
                                        </span>
                                        <span className="w-marker" style={{visibility: marker ? 'visible' : 'hidden'}} title={marker ? `Відмітив: ${marker}` : ''}>
                                            Відмітив: {marker ? shortenName(marker) : '—'}
                                        </span>
                                    </div>
                                    <div style={{ flexShrink: 0 }}>
                                        {badge}
                                    </div>
                                </div>
                            </div>
                        )}) : <div style={{ color: '#71717a', padding: '10px' }}>Співробітників не знайдено</div>}
                </div>
            </div>

            {hiddenWorkers.length > 0 && (
                <div className="panel hidden-list-panel">
                    <h2 className="panel-title">👁️‍🗨️ ВИНЯТКИ (ПРИХОВАНІ З ТАБЕЛІВ)</h2>
                    <div className="workers-grid">
                        {hiddenWorkers.map(w => (
                            <div key={w.id} className="worker-card" style={{opacity: 0.6, borderColor: '#3f3f46'}} onClick={() => openWorkerModal(w)}>
                                <div className="w-name" style={{color:'#a1a1aa'}} title={w.full_name}>{shortenName(w.full_name)}</div>

                                <div className="w-bottom">
                                    <div className="w-spec-wrapper">
                                        <span className="w-spec">{getRoleLabel(w.specialization)}</span>
                                        <span className="w-marker" style={{visibility: 'hidden'}}>Відмітив: —</span>
                                    </div>
                                    <div style={{ flexShrink: 0 }}>
                                        <span className="badge neutral">Стелс-режим</span>
                                    </div>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            )}

            <div className="panel" style={{ marginTop: '25px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>💳 ГЛОБАЛЬНІ СТАВКИ (БАЗА ЗП)</h2>
                    {!editRates ? (
                        <button className="action-btn" style={{ background: '#3f3f46' }} onClick={() => setEditRates(true)}>✏️ Редагувати</button>
                    ) : (
                        <div style={{ display: 'flex', gap: '8px' }}>
                            <button className="action-btn" style={{ background: '#10b981' }} onClick={saveRates}>✅ Зберегти</button>
                            <button className="action-btn" style={{ background: '#ef4444' }} onClick={() => { setEditRates(false); setTempRateHigh(rateHigh); setTempRateLow(rateLow); }}>❌</button>
                        </div>
                    )}
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: '15px' }}>
                    <div style={{ background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px solid #eab308' }}>
                        <div style={{ color: '#eab308', fontWeight: 'bold', textTransform: 'uppercase', marginBottom: '10px', fontSize: '0.85rem' }}>Пайщики / Сварщики</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                            <span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>
                                {editRates ? <input type="number" style={{ width: '80px', fontSize: '1.5rem', background: 'transparent', color: '#fff', border: '1px solid #eab308', borderRadius: '6px', textAlign: 'center' }} value={tempRateHigh} onChange={e => setTempRateHigh(Number(e.target.value))} /> : rateHigh}
                            </span>
                            <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн / год</span>
                        </div>
                    </div>
                    <div style={{ background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px solid #3b82f6' }}>
                        <div style={{ color: '#3b82f6', fontWeight: 'bold', textTransform: 'uppercase', marginBottom: '10px', fontSize: '0.85rem' }}>Інші спеціальності</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                            <span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>
                                {editRates ? <input type="number" style={{ width: '80px', fontSize: '1.5rem', background: 'transparent', color: '#fff', border: '1px solid #3b82f6', borderRadius: '6px', textAlign: 'center' }} value={tempRateLow} onChange={e => setTempRateLow(Number(e.target.value))} /> : rateLow}
                            </span>
                            <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн / год</span>
                        </div>
                    </div>
                </div>
            </div>

            {/* 🔥 СИСТЕМА ОПОВІЩЕНЬ (МІНІМАЛІСТИЧНА) ВНИЗУ */}
            <div className="panel" style={{ marginTop: '25px', borderColor: '#3f3f46', background: '#121214' }}>
                <h2 className="panel-title" style={{ color: '#a1a1aa', borderBottomColor: '#27272a', fontSize: '1rem', margin: '0 0 15px 0', paddingBottom: '10px' }}>
                    📢 СИСТЕМА ОПОВІЩЕНЬ
                </h2>

                <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap', alignItems: 'center' }}>
                    <textarea
                        style={{
                            flex: '1 1 300px', height: '50px', padding: '12px 15px', borderRadius: '10px',
                            background: '#09090b', color: '#fff', border: '1px solid #3f3f46',
                            fontSize: '1rem', resize: 'none', outline: 'none', boxSizing: 'border-box'
                        }}
                        placeholder="Напишіть текст оголошення..."
                        value={broadcastText}
                        onChange={e => setBroadcastText(e.target.value)}
                        disabled={isBroadcasting}
                    />

                    <div style={{ display: 'flex', gap: '10px', flex: '1 1 auto' }}>
                        <button
                            className="action-btn"
                            style={{ flex: 1, background: '#3b82f6', padding: '12px', fontSize: '0.95rem', whiteSpace: 'nowrap' }}
                            onClick={() => handleBroadcast('telegram')}
                            disabled={isBroadcasting}
                        >
                            {isBroadcasting ? '⏳ ВІДПРАВКА...' : '📨 В ТЕЛЕГРАМ'}
                        </button>
                        <button
                            className="action-btn"
                            style={{ flex: 1, background: '#8b5cf6', padding: '12px', fontSize: '0.95rem', whiteSpace: 'nowrap' }}
                            onClick={() => handleBroadcast('audio')}
                            disabled={isBroadcasting}
                        >
                            {isBroadcasting ? '🔊 ОЗВУЧЕННЯ...' : '🔊 В ЦЕХ'}
                        </button>
                    </div>
                </div>
            </div>

        </div>
    );
}