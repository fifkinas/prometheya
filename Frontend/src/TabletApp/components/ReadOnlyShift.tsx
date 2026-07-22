import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';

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

    if (loading) return <div className="screen"><div className="loader-spinner">⏳</div><div className="loader-text">Завантаження звіту...</div></div>;
    if (!data) return <div className="screen"><h1 className="screen-title" style={{color: '#ef4444'}}>Звіт не знайдено</h1><button className="btn-secondary" onClick={() => navigate(-1)}>Повернутися</button></div>;

    const dateObj = data.submitted_at ? new Date(data.submitted_at) : null;
    const timeString = dateObj ? dateObj.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' }) : 'Невідомо';

    return (
        <div className="mobile-container dashboard-view" style={{ padding: '20px', margin: '0 auto', maxWidth: '600px', width: '100%', boxSizing: 'border-box' }}>

            {/* 🔥 МОДАЛКА СКАРГИ (Пункт 9) */}
            {showComplaint && (
                <div className="print-modal-overlay">
                    <div className="print-modal-content" style={{ borderColor: '#ef4444', boxShadow: '0 25px 50px -12px rgba(239, 68, 68, 0.25)' }}>
                        <h2 className="modal-title" style={{ color: '#ef4444' }}>⚠️ Подати скаргу</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '20px', fontSize: '1.1rem' }}>Опишіть причину розбіжностей:</p>

                        <textarea
                            style={{
                                width: '100%', height: '120px', padding: '15px', fontSize: '1.1rem',
                                resize: 'none', marginBottom: '20px', boxSizing: 'border-box',
                                borderRadius: '12px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none'
                            }}
                            placeholder="Наприклад: Артем вказав 8 годин замість 9..."
                            value={complaintText}
                            onChange={e => setComplaintText(e.target.value)}
                            disabled={isSubmitting}
                            autoFocus
                        />

                        <button
                            className="print-confirm-btn"
                            style={{ background: '#ef4444', color: '#fff' }}
                            onClick={handleComplain}
                            disabled={isSubmitting || !complaintText.trim()}
                        >
                            {isSubmitting ? 'ВІДПРАВКА...' : 'ВІДПРАВИТИ СКАРГУ'}
                        </button>
                        <button className="cancel-btn" onClick={() => setShowComplaint(false)} disabled={isSubmitting}>
                            Скасувати
                        </button>
                    </div>
                </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '25px', width: '100%' }}>
                <h1 className="screen-title" style={{ margin: 0, fontSize: '1.8rem', textAlign: 'left' }}>ЗВІТ #{shiftId}</h1>
                <button style={{ background: 'transparent', border: 'none', color: '#a1a1aa', fontSize: '1.2rem', fontWeight: 'bold', cursor: 'pointer' }} onClick={() => navigate(-1)}>
                    ✕ ЗАКРИТИ
                </button>
            </div>

            {/* 🔥 ПЛАШКА АВТОРА З ТРИКУТНИКОМ (Пункт 8) */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: 'rgba(59, 130, 246, 0.1)', border: '1px solid rgba(59, 130, 246, 0.3)', padding: '20px', borderRadius: '20px', marginBottom: '30px', width: '100%', boxSizing: 'border-box' }}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '5px' }}>
                    <span style={{ fontSize: '0.9rem', color: '#60a5fa', textTransform: 'uppercase', fontWeight: 'bold' }}>Автор звіту</span>
                    <span style={{ fontSize: '1.2rem', color: '#fff', fontWeight: '900' }}>
                        {data.foreman_name} о {timeString}
                    </span>
                </div>

                <button
                    onClick={() => setShowComplaint(true)}
                    title="Поскаржитись на звіт"
                    style={{
                        background: 'rgba(239, 68, 68, 0.15)', color: '#ef4444', border: '1px solid rgba(239, 68, 68, 0.3)',
                        width: '50px', height: '50px', borderRadius: '16px', fontSize: '1.8rem',
                        display: 'flex', justifyContent: 'center', alignItems: 'center', cursor: 'pointer', transition: 'all 0.2s'
                    }}
                    onMouseDown={(e) => e.currentTarget.style.transform = 'scale(0.9)'}
                    onMouseUp={(e) => e.currentTarget.style.transform = 'scale(1)'}
                >
                    ⚠️
                </button>
            </div>

            {/* ЯВКА */}
            <div style={{ width: '100%', marginBottom: '30px' }}>
                <h2 style={{ color: '#a1a1aa', borderBottom: '2px solid #27272a', paddingBottom: '10px', fontSize: '1.1rem', textTransform: 'uppercase', letterSpacing: '1px' }}>📋 Явка</h2>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '15px' }}>
                    {data.attendances.map((a: any, i: number) => (
                        <div key={i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#18181b', padding: '15px 20px', borderRadius: '16px', borderLeft: `4px solid ${a.is_present ? '#10b981' : '#ef4444'}` }}>
                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '1.1rem', color: '#fff', fontWeight: 'bold' }}>{a.worker_name}</span>
                                <span style={{ color: '#71717a', fontSize: '0.9rem', marginTop: '2px' }}>{a.role}</span>
                            </div>
                            <span style={{ fontSize: '1.2rem', fontWeight: '900', color: a.is_present ? '#10b981' : '#ef4444' }}>
                                {a.is_present ? `${a.hours}г ${a.minutes}хв` : 'Відсутній'}
                            </span>
                        </div>
                    ))}
                </div>
            </div>

            {/* ВИРОБІТОК */}
            <div style={{ width: '100%', paddingBottom: '40px' }}>
                <h2 style={{ color: '#a1a1aa', borderBottom: '2px solid #27272a', paddingBottom: '10px', fontSize: '1.1rem', textTransform: 'uppercase', letterSpacing: '1px' }}>⚙️ Виробіток</h2>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '15px' }}>
                    {data.work_logs.length === 0 ? (
                        <p style={{color:'#71717a', textAlign: 'center', fontSize: '1.1rem', padding: '20px 0'}}>Немає записів про роботу.</p>
                    ) : data.work_logs.map((wl: any, i: number) => (
                        <div key={i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#18181b', padding: '15px 20px', borderRadius: '16px', borderLeft: '4px solid #eab308' }}>
                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '1.1rem', color: '#fff', fontWeight: 'bold' }}>{wl.worker_name}</span>
                                <span style={{ color: '#a1a1aa', fontSize: '0.9rem', marginTop: '4px' }}>Замовлення: {wl.order_number}</span>
                            </div>
                            <div style={{ textAlign: 'right' }}>
                                <div style={{ fontSize: '1.3rem', fontWeight: '900', color: '#eab308' }}>{wl.amount} шт.</div>
                                <div style={{ fontSize: '0.9rem', color: '#71717a', marginTop: '2px' }}>{wl.task_type}</div>
                            </div>
                        </div>
                    ))}
                </div>
            </div>

        </div>
    );
}