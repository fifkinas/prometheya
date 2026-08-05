import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';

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
    { value: 'assembler', label: 'Оператор комплектування' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'trainee', label: 'Стажер' },
    { value: 'student', label: 'Студент' }
];

const getRoleLabel = (dbVal: string | null | undefined) => {
    if (!dbVal) return 'Без посади';
    const safeVal = dbVal.trim().toLowerCase();
    const found = SPECIALIZATIONS.find(s => s.value.toLowerCase() === safeVal || s.label.toLowerCase() === safeVal);
    return found ? found.label : dbVal;
};

const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

export default function ReadOnlyShift() {
    const { shiftId } = useParams();
    const navigate = useNavigate();
    const [data, setData] = useState<any>(null);
    const [loading, setLoading] = useState(true);

    const [showComplaint, setShowComplaint] = useState(false);
    const [complaintText, setComplaintText] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);

    useEffect(() => {
        fetch(`/api/v1/foreman/shift/${shiftId}/readonly`, { credentials: 'include' })
            .then(res => res.json())
            .then(d => {
                if (d.status === 'success') setData(d);
                setLoading(false);
            })
            .catch(() => setLoading(false));
    }, [shiftId]);

    const handleComplain = async () => {
        if (!complaintText.trim()) return;
        setIsSubmitting(true);

        try {
            const res = await fetch(`/api/v1/foreman/shift/${shiftId}/complain`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ text: complaintText })
            });

            const responseData = await res.json();
            if (res.ok && responseData.status === 'success') {
                alert('✅ Скаргу успішно відправлено автору в Telegram!');
                setShowComplaint(false);
                setComplaintText('');
            } else {
                alert(`❌ Помилка: ${responseData.detail || 'Не вдалося відправити'}`);
            }
        } catch (err) {
            alert("❌ Помилка з'єднання з сервером");
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleClose = () => {
        if (window.history.length > 2) {
            navigate(-1);
        } else {
            window.close();
            navigate('/');
        }
    };

    if (loading) {
        return (
            <div className="min-h-screen bg-[#09090b] flex flex-col justify-center items-center">
                <div className="text-6xl animate-spin mb-5">⏳</div>
                <div className="text-[#a1a1aa] font-bold uppercase tracking-widest text-lg">Завантаження звіту...</div>
            </div>
        );
    }

    if (!data) {
        return (
            <div className="min-h-screen bg-[#09090b] flex flex-col justify-center items-center p-5">
                <h1 className="text-4xl font-black text-red-500 uppercase mb-8">Звіт не знайдено</h1>
                <button onClick={handleClose} className="px-10 py-4 bg-[#27272a] text-white rounded-2xl font-bold uppercase tracking-wide active:scale-95 transition-transform">Повернутися</button>
            </div>
        );
    }

    const dateObj = data.submitted_at ? new Date(data.submitted_at) : null;
    const timeString = dateObj ? dateObj.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' }) : 'Невідомо';

    return (
        <div className="min-h-screen bg-[#09090b] p-5 w-full flex justify-center font-sans">
            <div className="w-full max-w-[600px] flex flex-col animate-fade-in">

                {/* МОДАЛКА СКАРГИ */}
                {showComplaint && (
                    <div className="fixed inset-0 bg-black/70 backdrop-blur-md z-[999999] flex flex-col justify-end items-center p-4 pb-10" onClick={() => setShowComplaint(false)}>
                        <div className="w-full max-w-[400px] animate-fade-in-up" onClick={e => e.stopPropagation()}>
                            <div className="bg-[#1c1c1e]/95 backdrop-blur-xl rounded-[24px] p-6 shadow-2xl border border-red-500/20">
                                <h2 className="text-red-500 text-xl font-black uppercase mb-2 text-center">⚠️ Подати скаргу</h2>
                                <p className="text-[#a1a1aa] text-sm text-center mb-6">Опишіть причину розбіжностей у звіті:</p>

                                <textarea
                                    className="w-full h-[120px] p-4 text-[15px] font-medium resize-none mb-5 rounded-2xl bg-[#09090b] text-white border border-[#3f3f46] outline-none focus:border-red-500/50 transition-colors"
                                    placeholder="Наприклад: Артем вказав 8 годин замість 9..."
                                    value={complaintText}
                                    onChange={e => setComplaintText(e.target.value)}
                                    disabled={isSubmitting}
                                    autoFocus
                                />

                                <div className="flex flex-col gap-3">
                                    <button
                                        className="w-full py-4 bg-red-500/10 text-red-500 border border-red-500/30 hover:bg-red-500 hover:text-white rounded-2xl font-bold uppercase tracking-wide transition-all active:scale-[0.98] disabled:opacity-50 disabled:active:scale-100"
                                        onClick={handleComplain}
                                        disabled={isSubmitting || !complaintText.trim()}
                                    >
                                        {isSubmitting ? 'ВІДПРАВКА...' : 'ВІДПРАВИТИ СКАРГУ'}
                                    </button>
                                    <button
                                        className="w-full py-4 bg-transparent text-[#8e8e93] hover:text-white hover:bg-[#2c2c2e] rounded-2xl font-bold uppercase tracking-wide transition-colors"
                                        onClick={() => setShowComplaint(false)}
                                        disabled={isSubmitting}
                                    >
                                        СКАСУВАТИ
                                    </button>
                                </div>
                            </div>
                        </div>
                    </div>
                )}

                {/* ШАПКА */}
                <div className="flex justify-between items-center mb-6">
                    <h1 className="text-3xl font-black text-white m-0 tracking-tight">ЗВІТ #{shiftId}</h1>
                    <button className="bg-transparent border-none text-[#a1a1aa] text-sm font-bold cursor-pointer hover:text-white transition-colors uppercase tracking-wider" onClick={handleClose}>
                        ✕ Закрити
                    </button>
                </div>

                {/* ІНФО ПРО АВТОРА */}
                <div className="flex justify-between items-center bg-blue-500/10 border border-blue-500/30 p-5 rounded-[24px] mb-8">
                    <div className="flex flex-col gap-1">
                        <span className="text-[11px] text-blue-400 uppercase font-black tracking-widest">Автор звіту</span>
                        <span className="text-lg text-white font-black">
                            {data.foreman_name} о {timeString}
                        </span>
                    </div>
                    <button
                        onClick={() => setShowComplaint(true)}
                        title="Поскаржитись на звіт"
                        className="bg-red-500/15 text-red-500 border border-red-500/30 w-12 h-12 rounded-2xl text-xl flex justify-center items-center cursor-pointer transition-all hover:bg-red-500/25 active:scale-90"
                    >
                        ⚠️
                    </button>
                </div>

                {/* ЯВКА */}
                <div className="w-full mb-8">
                    <h2 className="text-[#a1a1aa] border-b border-[#27272a] pb-3 text-sm font-black uppercase tracking-widest">📋 Явка</h2>
                    <div className="flex flex-col gap-3 mt-4">
                        {data.attendances.map((a: any, i: number) => (
                            <div key={i} className={`flex justify-between items-center bg-[#18181b] p-4 sm:px-6 rounded-[20px] border-l-4 ${a.is_present ? 'border-[#10b981]' : 'border-[#ef4444]'}`}>
                                <div className="flex flex-col">
                                    <span className="text-[17px] text-white font-semibold tracking-tight">{a.worker_name}</span>
                                    <span className="text-[#71717a] text-[13px] mt-0.5 uppercase font-medium">{getRoleLabel(a.role)}</span>
                                </div>
                                <span className={`text-[19px] font-black ${a.is_present ? (a.hours >= 9 ? 'text-[#10b981]' : 'text-[#eab308]') : 'text-[#ef4444]'}`}>
                                    {a.is_present ? formatTime(a.hours, a.minutes) : 'ВІДСУТНІЙ'}
                                </span>
                            </div>
                        ))}
                    </div>
                </div>

                {/* ВИРОБІТОК */}
                <div className="w-full pb-10">
                    <h2 className="text-[#a1a1aa] border-b border-[#27272a] pb-3 text-sm font-black uppercase tracking-widest">⚙️ Виробіток</h2>
                    <div className="flex flex-col gap-3 mt-4">
                        {data.work_logs.length === 0 ? (
                            <p className="text-[#71717a] text-center text-sm font-medium py-5">Немає записів про роботу.</p>
                        ) : data.work_logs.map((wl: any, i: number) => (
                            <div key={i} className="flex justify-between items-center bg-[#18181b] p-4 sm:px-6 rounded-[20px] border-l-4 border-[#eab308]">
                                <div className="flex flex-col">
                                    <span className="text-[17px] text-white font-semibold tracking-tight">{wl.worker_name}</span>
                                    <span className="text-[#a1a1aa] text-[13px] mt-1 font-medium">Замовлення: {wl.order_number}</span>
                                </div>
                                <div className="text-right flex flex-col items-end">
                                    <div className="text-[20px] font-black text-[#eab308] leading-none">{wl.amount} <span className="text-sm">шт.</span></div>
                                    <div className="text-[11px] text-[#71717a] mt-1.5 uppercase font-bold tracking-wider">{wl.task_type}</div>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>

            </div>
        </div>
    );
}