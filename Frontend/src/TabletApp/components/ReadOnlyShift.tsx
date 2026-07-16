import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';

export default function ReadOnlyShift() {
    const { shiftId } = useParams();
    const navigate = useNavigate();
    const [data, setData] = useState<any>(null);
    const [loading, setLoading] = useState(true);

    const [showComplaint, setShowComplaint] = useState(false);
    const [complaintText, setComplaintText] = useState('');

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
        if (!complaintText) return;

        try {
            const res = await fetch(`/api/v1/foreman/shift/${shiftId}/complain`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ text: complaintText })
            });

            const data = await res.json();
            if (res.ok && data.status === 'success') {
                alert('Скаргу успішно відправлено автору в Telegram!');
                setShowComplaint(false);
                setComplaintText('');
            } else {
                alert(`Помилка: ${data.detail || 'Не вдалося відправити'}`);
            }
        } catch (err) {
            alert('Помилка з\'єднання з сервером');
        }
    };

    if (loading) return <div className="screen"><h1 className="screen-title">Завантаження...</h1></div>;
    if (!data) return <div className="screen"><h1 className="screen-title" style={{color: '#ef4444'}}>Помилка завантаження звіту</h1></div>;

    const dateObj = data.submitted_at ? new Date(data.submitted_at) : null;
    const timeString = dateObj ? dateObj.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' }) : 'Невідомо';

    return (
        <div className="screen fade-in-up" style={{ maxWidth: '1000px', width: '100%', padding: '20px', margin: '0 auto', position: 'relative' }}>

            {/* Модальное окно для подачи жалобы */}
            {showComplaint && (
                <div style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.85)', display: 'flex', justifyContent: 'center', alignItems: 'center', zIndex: 1000, padding: '20px' }}>
                    <div className="fade-in-up" style={{ background: '#18181b', padding: '30px', borderRadius: '24px', border: '2px solid #ef4444', width: '100%', maxWidth: '450px' }}>
                        <h2 style={{ color: '#ef4444', marginTop: 0, fontSize: '2rem' }}>⚠️ Подати скаргу</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '20px', fontSize: '1.2rem' }}>Опишіть причину розбіжностей:</p>
                        <textarea
                            className="kiosk-input"
                            style={{ width: '100%', height: '120px', padding: '15px', fontSize: '1.2rem', resize: 'none', marginBottom: '20px', boxSizing: 'border-box' }}
                            placeholder="Наприклад: Артем вказав невірну кількість для замовлення..."
                            value={complaintText}
                            onChange={e => setComplaintText(e.target.value)}
                        />
                        <button className="btn-primary" style={{ background: 'linear-gradient(135deg, #ef4444 0%, #b91c1c 100%)', width: '100%', marginBottom: '10px' }} onClick={handleComplain}>
                            Відправити скаргу
                        </button>
                        <button className="btn-secondary" style={{ width: '100%' }} onClick={() => setShowComplaint(false)}>
                            Скасувати
                        </button>
                    </div>
                </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '30px' }}>
                <h1 className="screen-title" style={{ margin: 0, fontSize: '2rem' }}>Перегляд звіту #{shiftId}</h1>
                <button className="btn-secondary" style={{ margin: 0, padding: '10px 20px', width: 'auto' }} onClick={() => navigate(-1)}>← Назад</button>
            </div>

            {/* ПЛАШКА АУДИТА: КТО И КОГДА СДАЛ */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: 'rgba(59, 130, 246, 0.1)', border: '1px solid rgba(59, 130, 246, 0.3)', padding: '15px 25px', borderRadius: '15px', marginBottom: '30px', flexWrap: 'wrap', gap: '15px' }}>
                <div style={{ fontSize: '1.2rem', color: '#60a5fa' }}>
                    ℹ️ <b>Змінено:</b> {data.foreman_name} о {timeString}
                </div>
                <button
                    onClick={() => setShowComplaint(true)}
                    style={{ background: '#ef4444', color: '#fff', border: 'none', padding: '12px 20px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '8px' }}
                >
                    ⚠️ Поскаржитись
                </button>
            </div>

            {/* ЯВКА */}
            <h2 style={{ color: '#fff', borderBottom: '1px solid #3f3f46', paddingBottom: '10px', textAlign: 'left' }}>📋 Явка</h2>
            <div style={{ marginBottom: '30px', display: 'grid', gap: '10px' }}>
                {data.attendances.map((a: any, i: number) => (
                    <div key={i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#18181b', padding: '15px 20px', borderRadius: '12px', borderLeft: `4px solid ${a.is_present ? '#10b981' : '#ef4444'}` }}>
                        <span style={{ fontSize: '1.2rem', color: '#fff' }}>{a.worker_name} <span style={{color:'#71717a', fontSize: '1rem'}}>({a.role})</span></span>
                        <span style={{ fontSize: '1.2rem', fontWeight: 'bold', color: a.is_present ? '#10b981' : '#ef4444' }}>
                            {a.is_present ? `Присутній (${a.hours} год)` : 'Відсутній'}
                        </span>
                    </div>
                ))}
            </div>

            {/* ВЫРАБОТКА */}
            <h2 style={{ color: '#fff', borderBottom: '1px solid #3f3f46', paddingBottom: '10px', textAlign: 'left' }}>⚙️ Виробіток</h2>
            <div style={{ display: 'grid', gap: '10px' }}>
                {data.work_logs.length === 0 ? (
                    <p style={{color:'#71717a', textAlign: 'left', fontSize: '1.2rem'}}>Немає записів про роботу.</p>
                ) : data.work_logs.map((wl: any, i: number) => (
                    <div key={i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#18181b', padding: '15px 20px', borderRadius: '12px', borderLeft: '4px solid #f59e0b' }}>
                        <div style={{ textAlign: 'left' }}>
                            <div style={{ fontSize: '1.2rem', color: '#fff', fontWeight: 'bold' }}>{wl.worker_name}</div>
                            <div style={{ color: '#a1a1aa', fontSize: '1.1rem', marginTop: '4px' }}>Замовлення: {wl.order_number}</div>
                        </div>
                        <div style={{ fontSize: '1.4rem', fontWeight: 'bold', color: '#f59e0b', textAlign: 'right' }}>
                            {wl.amount} шт.<br/>
                            <span style={{fontSize: '1.1rem', color:'#71717a'}}>{wl.task_type}</span>
                        </div>
                    </div>
                ))}
            </div>

        </div>
    );
}