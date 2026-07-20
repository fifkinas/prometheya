import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

export default function AttendanceTab({ state, actions, computed }: any) {
    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {/* 🔥 ЧОРНО-ЖОВТІ МІНІМАЛІСТИЧНІ ФІЛЬТРИ */}
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '15px' }}>
                <button
                    onClick={() => actions.setShowPresent(!state.showPresent)}
                    style={{ padding: '8px 14px', borderRadius: '12px', background: state.showPresent ? '#10b981' : '#18181b', color: state.showPresent ? '#000' : '#a1a1aa', border: `1px solid ${state.showPresent ? '#10b981' : '#3f3f46'}`, cursor: 'pointer', fontSize: '1rem', fontWeight: 'bold' }}
                >
                    Присутні {state.showPresent ? '✓' : ''}
                </button>
                <button
                    onClick={() => actions.setShowAbsent(!state.showAbsent)}
                    style={{ padding: '8px 14px', borderRadius: '12px', background: state.showAbsent ? '#ef4444' : '#18181b', color: state.showAbsent ? '#fff' : '#a1a1aa', border: `1px solid ${state.showAbsent ? '#ef4444' : '#3f3f46'}`, cursor: 'pointer', fontSize: '1rem', fontWeight: 'bold' }}
                >
                    Відсутні {state.showAbsent ? '✓' : ''}
                </button>

                <div style={{ width: '1px', background: '#3f3f46', margin: '0 5px' }}></div>

                {Object.keys(state.activeFilters || {}).map(spec => (
                    <button
                        key={spec}
                        onClick={() => actions.toggleFilter(spec)}
                        style={{ padding: '8px 14px', borderRadius: '12px', background: state.activeFilters[spec] ? '#eab308' : '#18181b', color: state.activeFilters[spec] ? '#000' : '#a1a1aa', border: `1px solid ${state.activeFilters[spec] ? '#eab308' : '#3f3f46'}`, cursor: 'pointer', fontSize: '1rem', fontWeight: 'bold', transition: 'all 0.2s' }}
                    >
                        {spec} {state.activeFilters[spec] ? '✓' : ''}
                    </button>
                ))}
            </div>

            <input
                type="text"
                className="kiosk-input search-input"
                placeholder="🔍 Пошук працівника..."
                value={state.searchQuery}
                onChange={(e) => actions.setSearchQuery(e.target.value)}
                style={{ width: '100%', maxWidth: '100%', marginBottom: '15px', fontSize: '1.2rem', textAlign: 'left', paddingLeft: '20px' }}
            />

            <div style={{ maxHeight: '45vh', overflowY: 'auto', paddingRight: '10px' }}>
                {computed.filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = state.attendance[w.id] || { isPresent: true, hours: 8 };
                    const specLabel = getWorkerSpec(w);

                    return (
                        <div key={w.id} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: '#18181b', padding: '15px 20px', borderRadius: '15px', marginBottom: '10px', border: `1px solid ${att.isPresent ? '#eab308' : '#3f3f46'}`, transition: 'all 0.2s' }}>
                            <div style={{ flex: 1 }}>
                                <span style={{ fontSize: '1.3rem', fontWeight: 'bold', color: att.isPresent ? '#fff' : '#71717a' }}>{w.full_name || 'Невідомо'}</span>
                                <span style={{ fontSize: '1rem', color: att.isPresent ? '#eab308' : '#52525b', marginLeft: '10px', fontWeight: 'bold' }}>({specLabel})</span>
                            </div>

                            <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                                {att.isPresent && (
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                        <span style={{ color: '#a1a1aa', fontSize: '1rem', textTransform: 'uppercase' }}>Годин:</span>
                                        <input
                                            type="text"
                                            inputMode="numeric"
                                            pattern="[0-9]*"
                                            className="kiosk-input"
                                            value={att.hours}
                                            onChange={(e) => actions.handleHoursChange(w.id, e.target.value)}
                                            onBlur={() => actions.handleHoursBlur(w.id)}
                                            style={{ width: '60px', height: '45px', fontSize: '1.5rem', padding: '5px', textAlign: 'center' }}
                                        />
                                    </div>
                                )}
                                <button
                                    onClick={() => actions.toggleAttendance(w.id)}
                                    style={{ padding: '12px 20px', fontSize: '1rem', fontWeight: 'bold', borderRadius: '12px', border: 'none', cursor: 'pointer', background: att.isPresent ? '#10b981' : '#27272a', color: att.isPresent ? '#fff' : '#a1a1aa', transition: 'background 0.2s', width: '130px' }}
                                >
                                    {att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ'}
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>
        </div>
    );
}