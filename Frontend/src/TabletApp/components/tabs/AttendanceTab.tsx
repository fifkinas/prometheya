import { useState } from 'react';
import { createPortal } from 'react-dom';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec, getShortSpecName } from '@/TabletApp/components/useForemanDashboard';

const ABSENCE_REASONS_MAP: Record<string, { label: string, color: string }> = {
    'sick': { label: '🏥 Лікарняний', color: '#60a5fa' },
    'vacation': { label: '🌴 Відпустка', color: '#10b981' },
    'personal': { label: '🏠 Свій рахунок', color: '#eab308' },
    'truancy': { label: '🚫 Прогул', color: '#ef4444' },
};

export default function AttendanceTab({ state, actions, computed, onRequireAbsenceReason }: any) {
    // 🔥 НОВІ СТЕЙТИ ДЛЯ ДЕТАЛІЗАЦІЇ
    const [showAbsenceDetails, setShowAbsenceDetails] = useState(false);
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

    // Фільтруємо робітників з урахуванням нових фільтрів відсутності
    const finalWorkers = computed.filteredWorkers.filter((w: WorkerInfo) => {
        if (!activeAbsenceFilter) return true;
        const att = state.attendance[w.id];
        if (!att || att.isPresent) return false; // Якщо присутній, а ми шукаємо відсутніх за причиною
        return att.absence_reason === activeAbsenceFilter;
    });

    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column' }}>

            {/* ОСНОВНІ ФІЛЬТРИ */}
            <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginBottom: '15px', alignItems: 'center' }}>
                <div style={{ display: 'flex', gap: '8px', background: '#18181b', padding: '6px', borderRadius: '14px', border: '1px solid #3f3f46' }}>
                    <button onClick={() => actions.setShowPresent(!state.showPresent)} style={{ padding: '10px 18px', borderRadius: '10px', background: state.showPresent ? '#10b981' : 'transparent', color: state.showPresent ? '#000' : '#a1a1aa', border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: '900', transition: 'all 0.2s' }}>✅ Присутні</button>
                    <button onClick={() => actions.setShowAbsent(!state.showAbsent)} style={{ padding: '10px 18px', borderRadius: '10px', background: state.showAbsent ? '#ef4444' : 'transparent', color: state.showAbsent ? '#fff' : '#a1a1aa', border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: '900', transition: 'all 0.2s' }}>❌ Відсутні</button>
                </div>

                <div style={{ width: '2px', height: '30px', background: '#3f3f46', margin: '0 5px' }}></div>

                {/* Фільтри за посадами */}
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    {computed.availableSpecs.map((spec: string) => (
                        <button key={spec} onClick={() => actions.toggleFilter(spec)} style={{ padding: '8px 16px', borderRadius: '12px', background: state.activeFilters[spec] !== false ? '#eab308' : '#18181b', color: state.activeFilters[spec] !== false ? '#000' : '#a1a1aa', border: `1px solid ${state.activeFilters[spec] !== false ? '#eab308' : '#3f3f46'}`, cursor: 'pointer', fontSize: '1rem', fontWeight: 'bold', transition: 'all 0.2s' }}>
                            {getShortSpecName(spec)} {state.activeFilters[spec] !== false ? '✓' : ''}
                        </button>
                    ))}
                </div>
            </div>

            {/* 🔥 ПАНЕЛЬ ДЕТАЛІЗАЦІЇ ВІДСУТНОСТЕЙ */}
            <div style={{ background: '#121214', border: '1px solid #27272a', borderRadius: '16px', padding: '15px', marginBottom: '20px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span style={{ color: '#fff', fontWeight: 'bold', fontSize: '1.1rem' }}>🔍 Деталізація відсутностей</span>
                    <label style={{ display: 'flex', alignItems: 'center', cursor: 'pointer', gap: '10px' }}>
                        <input
                            type="checkbox"
                            checked={showAbsenceDetails}
                            onChange={(e) => {
                                setShowAbsenceDetails(e.target.checked);
                                if (!e.target.checked) setActiveAbsenceFilter(null);
                            }}
                            style={{ width: '20px', height: '20px', accentColor: '#eab308' }}
                        />
                        <span style={{ color: '#a1a1aa' }}>Показувати причини</span>
                    </label>
                </div>

                {/* Суб-фільтри з'являються тільки якщо увімкнена деталізація */}
                {showAbsenceDetails && (
                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginTop: '15px', paddingTop: '15px', borderTop: '1px dashed #3f3f46' }}>
                        <button
                            onClick={() => setActiveAbsenceFilter(null)}
                            style={{ padding: '8px 16px', borderRadius: '10px', background: activeAbsenceFilter === null ? '#3f3f46' : 'transparent', color: '#fff', border: '1px solid #3f3f46', cursor: 'pointer', fontWeight: 'bold' }}
                        >Всі</button>
                        {Object.entries(ABSENCE_REASONS_MAP).map(([key, data]) => (
                            <button
                                key={key}
                                onClick={() => setActiveAbsenceFilter(key)}
                                style={{ padding: '8px 16px', borderRadius: '10px', background: activeAbsenceFilter === key ? `${data.color}20` : 'transparent', color: activeAbsenceFilter === key ? data.color : '#a1a1aa', border: `1px solid ${activeAbsenceFilter === key ? data.color : '#3f3f46'}`, cursor: 'pointer', fontWeight: 'bold', transition: '0.2s' }}
                            >
                                {data.label}
                            </button>
                        ))}
                    </div>
                )}
            </div>

            <input type="text" className="kiosk-input search-input" placeholder="🔍 Пошук працівника..." value={state.searchQuery} onChange={(e) => actions.setSearchQuery(e.target.value)} style={{ width: '100%', boxSizing: 'border-box', marginBottom: '20px', fontSize: '1.2rem', padding: '15px 20px', borderRadius: '12px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }} />

            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', paddingBottom: '20px' }}>
                {finalWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = state.attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                    const specLabel = getWorkerSpec(w);

                    // Визначаємо, як рендерити кнопку статусу
                    let statusBtnText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                    let statusBtnBg = att.isPresent ? '#10b981' : '#27272a';
                    let statusBtnColor = att.isPresent ? '#fff' : '#a1a1aa';

                    if (!att.isPresent && showAbsenceDetails && att.absence_reason) {
                        const reasonData = ABSENCE_REASONS_MAP[att.absence_reason];
                        if (reasonData) {
                            statusBtnText = reasonData.label;
                            statusBtnBg = `${reasonData.color}20`; // Напівпрозорий фон
                            statusBtnColor = reasonData.color;
                        }
                    }

                    return (
                        <div key={w.id} style={{ display: 'flex', flexDirection: 'column', gap: '15px', background: '#18181b', padding: '18px', borderRadius: '16px', border: `1px solid ${att.isPresent ? '#eab308' : '#3f3f46'}`, transition: 'all 0.2s' }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                                <div style={{ display: 'flex', flexDirection: 'column' }}>
                                    <span style={{ fontSize: '1.2rem', fontWeight: '900', color: att.isPresent ? '#fff' : '#71717a', lineHeight: '1.2' }}>{w.full_name || 'Невідомо'}</span>
                                    <span style={{ fontSize: '1rem', color: att.isPresent ? '#eab308' : '#52525b', fontWeight: 'bold', marginTop: '4px' }}>{getShortSpecName(specLabel)}</span>
                                </div>
                                <button onClick={() => actions.setInfoModalWorker(w)} style={{ background: 'transparent', border: 'none', color: '#3b82f6', fontSize: '1.5rem', cursor: 'pointer', padding: 0 }}>ℹ️</button>
                            </div>

                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>

                                {/* ІНПУТИ ГОДИН */}
                                <div style={{ visibility: att.isPresent ? 'visible' : 'hidden', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <span style={{ color: '#a1a1aa', fontSize: '1rem', fontWeight: 'bold' }}>ГОД:</span>
                                    <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => actions.handleHoursChange(w.id, e.target.value)} onBlur={() => actions.handleHoursBlur(w.id)} style={{ width: '45px', height: '40px', fontSize: '1.2rem', fontWeight: 'bold', textAlign: 'center', borderRadius: '8px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff' }} />
                                    <span style={{ color: '#a1a1aa', fontSize: '1rem', fontWeight: 'bold' }}>ХВ:</span>
                                    <select value={att.minutes || 0} onChange={(e) => actions.handleMinutesChange(w.id, parseInt(e.target.value))} style={{ width: '60px', height: '40px', fontSize: '1.1rem', fontWeight: 'bold', textAlign: 'center', borderRadius: '8px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff', appearance: 'none', cursor: 'pointer', paddingLeft: '8px' }}>
                                        <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                    </select>
                                </div>

                                <button
                                    onClick={() => {
                                        if (att.isPresent && onRequireAbsenceReason) {
                                            onRequireAbsenceReason(w);
                                        } else {
                                            actions.toggleAttendance(w.id);
                                        }
                                    }}
                                    style={{ padding: '10px 16px', fontSize: '1.1rem', fontWeight: '900', borderRadius: '10px', border: att.isPresent ? 'none' : `1px solid ${statusBtnColor}`, cursor: 'pointer', background: statusBtnBg, color: statusBtnColor, transition: '0.2s' }}
                                >
                                    {statusBtnText}
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* Інфо-модалка */}
            {state.infoModalWorker && createPortal(
                <div style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.85)', zIndex: 999999, display: 'flex', justifyContent: 'center', alignItems: 'center', padding: '20px' }}>
                    <div className="fade-in-up" style={{ background: '#18181b', padding: '30px', borderRadius: '24px', width: '100%', maxWidth: '400px', border: '1px solid #3f3f46', textAlign: 'center', boxShadow: '0 25px 50px -12px rgba(0,0,0,0.5)' }}>
                        <div style={{ fontSize: '4rem', marginBottom: '15px' }}>👤</div>
                        <h2 style={{ color: '#fff', marginBottom: '10px', textTransform: 'uppercase', fontSize: '1.4rem' }}>{state.infoModalWorker.full_name}</h2>
                        <p style={{ color: '#eab308', fontSize: '1.1rem', marginBottom: '5px', fontWeight: 'bold' }}>{getWorkerSpec(state.infoModalWorker)}</p>
                        <p style={{ color: '#a1a1aa', fontSize: '1.1rem', marginBottom: '30px', fontWeight: 'bold' }}>ID: {state.infoModalWorker.unique_code}</p>
                        <button onClick={() => actions.setInfoModalWorker(null)} style={{ padding: '16px', width: '100%', background: '#27272a', color: '#fff', border: 'none', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', textTransform: 'uppercase' }}>Закрити</button>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}