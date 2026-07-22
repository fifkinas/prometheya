import { createPortal } from 'react-dom';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec, getShortSpecName } from '@/TabletApp/components/useForemanDashboard';

export default function AttendanceTab({ state, actions, computed }: any) {
    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column' }}>

            {/* 🔥 ФАЗА 2: ОПТИМІЗАЦІЯ ФІЛЬТРІВ (Присутні/Відсутні на першому місці) */}
            <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginBottom: '20px', alignItems: 'center' }}>
                <div style={{ display: 'flex', gap: '8px', background: '#18181b', padding: '6px', borderRadius: '14px', border: '1px solid #3f3f46' }}>
                    <button
                        onClick={() => actions.setShowPresent(!state.showPresent)}
                        style={{ padding: '10px 18px', borderRadius: '10px', background: state.showPresent ? '#10b981' : 'transparent', color: state.showPresent ? '#000' : '#a1a1aa', border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: '900', transition: 'all 0.2s' }}
                    >
                        ✅ Присутні
                    </button>
                    <button
                        onClick={() => actions.setShowAbsent(!state.showAbsent)}
                        style={{ padding: '10px 18px', borderRadius: '10px', background: state.showAbsent ? '#ef4444' : 'transparent', color: state.showAbsent ? '#fff' : '#a1a1aa', border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: '900', transition: 'all 0.2s' }}
                    >
                        ❌ Відсутні
                    </button>
                </div>

                <div style={{ width: '2px', height: '30px', background: '#3f3f46', margin: '0 5px' }}></div>

                {/* Фільтри за посадами */}
                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                    {computed.availableSpecs.map((spec: string) => (
                        <button
                            key={spec}
                            onClick={() => actions.toggleFilter(spec)}
                            style={{
                                padding: '8px 16px', borderRadius: '12px',
                                background: state.activeFilters[spec] !== false ? '#eab308' : '#18181b',
                                color: state.activeFilters[spec] !== false ? '#000' : '#a1a1aa',
                                border: `1px solid ${state.activeFilters[spec] !== false ? '#eab308' : '#3f3f46'}`,
                                cursor: 'pointer', fontSize: '1rem', fontWeight: 'bold', transition: 'all 0.2s'
                            }}
                        >
                            {getShortSpecName(spec)} {state.activeFilters[spec] !== false ? '✓' : ''}
                        </button>
                    ))}
                </div>
            </div>

            <input
                type="text"
                className="kiosk-input search-input"
                placeholder="🔍 Пошук працівника..."
                value={state.searchQuery}
                onChange={(e) => actions.setSearchQuery(e.target.value)}
                style={{ width: '100%', boxSizing: 'border-box', marginBottom: '20px', fontSize: '1.2rem', padding: '15px 20px', borderRadius: '12px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }}
            />

            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', paddingBottom: '20px' }}>
                {computed.filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = state.attendance[w.id] || { isPresent: true, hours: 9, minutes: 0 };
                    const specLabel = getWorkerSpec(w);

                    return (
                        <div key={w.id} style={{ display: 'flex', flexDirection: 'column', gap: '15px', background: '#18181b', padding: '18px', borderRadius: '16px', border: `1px solid ${att.isPresent ? '#eab308' : '#3f3f46'}`, transition: 'all 0.2s' }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                                <div style={{ display: 'flex', flexDirection: 'column' }}>
                                    <span style={{ fontSize: '1.2rem', fontWeight: '900', color: att.isPresent ? '#fff' : '#71717a', lineHeight: '1.2' }}>{w.full_name || 'Невідомо'}</span>
                                    <span style={{ fontSize: '1rem', color: att.isPresent ? '#eab308' : '#52525b', fontWeight: 'bold', marginTop: '4px' }}>
                                        {getShortSpecName(specLabel)}
                                    </span>
                                </div>
                                <button onClick={() => actions.setInfoModalWorker(w)} style={{ background: 'transparent', border: 'none', color: '#3b82f6', fontSize: '1.5rem', cursor: 'pointer', padding: 0 }}>
                                    ℹ️
                                </button>
                            </div>

                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                <div style={{ visibility: att.isPresent ? 'visible' : 'hidden', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <span style={{ color: '#a1a1aa', fontSize: '1rem', fontWeight: 'bold' }}>ГОД:</span>
                                    <input
                                        type="text"
                                        inputMode="numeric"
                                        pattern="[0-9]*"
                                        value={att.hours}
                                        onChange={(e) => actions.handleHoursChange(w.id, e.target.value)}
                                        onBlur={() => actions.handleHoursBlur(w.id)}
                                        style={{ width: '45px', height: '40px', fontSize: '1.2rem', fontWeight: 'bold', textAlign: 'center', borderRadius: '8px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff' }}
                                    />
                                    <span style={{ color: '#a1a1aa', fontSize: '1rem', fontWeight: 'bold' }}>ХВ:</span>
                                    <select
                                        value={att.minutes || 0}
                                        onChange={(e) => actions.handleMinutesChange(w.id, parseInt(e.target.value))}
                                        style={{ width: '60px', height: '40px', fontSize: '1.1rem', fontWeight: 'bold', textAlign: 'center', borderRadius: '8px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff', appearance: 'none', cursor: 'pointer', paddingLeft: '8px' }}
                                    >
                                        <option value={0}>00</option>
                                        <option value={15}>15</option>
                                        <option value={30}>30</option>
                                        <option value={45}>45</option>
                                    </select>
                                </div>

                                <button
                                    onClick={() => actions.toggleAttendance(w.id)}
                                    style={{ padding: '10px 16px', fontSize: '1.1rem', fontWeight: '900', borderRadius: '10px', border: 'none', cursor: 'pointer', background: att.isPresent ? '#10b981' : '#27272a', color: att.isPresent ? '#fff' : '#a1a1aa', transition: 'background 0.2s' }}
                                >
                                    {att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ'}
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* Інфо-модалка (залишилась без змін) */}
            {state.infoModalWorker && createPortal(
                <div style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.85)', zIndex: 999999, display: 'flex', justifyContent: 'center', alignItems: 'center', padding: '20px' }}>
                    <div className="fade-in-up" style={{ background: '#18181b', padding: '30px', borderRadius: '24px', width: '100%', maxWidth: '400px', border: '1px solid #3f3f46', textAlign: 'center', boxShadow: '0 25px 50px -12px rgba(0,0,0,0.5)' }}>
                        <div style={{ fontSize: '4rem', marginBottom: '15px' }}>👤</div>
                        <h2 style={{ color: '#fff', marginBottom: '10px', textTransform: 'uppercase', fontSize: '1.4rem' }}>{state.infoModalWorker.full_name}</h2>
                        <p style={{ color: '#eab308', fontSize: '1.1rem', marginBottom: '5px', fontWeight: 'bold' }}>{getWorkerSpec(state.infoModalWorker)}</p>
                        <p style={{ color: '#a1a1aa', fontSize: '1.1rem', marginBottom: '30px', fontWeight: 'bold' }}>ID: {state.infoModalWorker.unique_code}</p>

                        {state.deleteConfirmWorkerId === state.infoModalWorker.id ? (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', animation: 'fadeUp 0.3s forwards' }}>
                                <p style={{ color: '#ef4444', fontWeight: '900', margin: '0 0 10px 0', fontSize: '1.1rem' }}>ВИ ВПЕВНЕНІ? ДІЮ НЕМОЖЛИВО СКАСУВАТИ!</p>
                                <button onClick={() => actions.deleteWorker(state.infoModalWorker.id, true)} style={{ padding: '16px', background: '#ef4444', color: '#fff', border: 'none', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', textTransform: 'uppercase' }}>
                                    ТАК, ВИДАЛИТИ НАЗАВЖДИ
                                </button>
                                <button onClick={() => actions.setDeleteConfirmWorkerId(null)} style={{ padding: '16px', background: '#27272a', color: '#fff', border: 'none', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', textTransform: 'uppercase' }}>
                                    СКАСУВАТИ
                                </button>
                            </div>
                        ) : (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '15px' }}>
                                <button onClick={() => actions.setDeleteConfirmWorkerId(state.infoModalWorker.id)} style={{ padding: '16px', background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', border: '1px solid #ef4444', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', textTransform: 'uppercase' }}>
                                    🗑️ ВИДАЛИТИ ПРАЦІВНИКА
                                </button>
                                <button onClick={() => { actions.setInfoModalWorker(null); actions.setDeleteConfirmWorkerId(null); }} style={{ padding: '16px', background: '#27272a', color: '#fff', border: 'none', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900', cursor: 'pointer', textTransform: 'uppercase' }}>
                                    Закрити
                                </button>
                            </div>
                        )}
                    </div>
                </div>,
                document.body
            )}
        </div>
    );
}