import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

export default function AttendanceTab({ state, actions, computed }: any) {
    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {/* 🔥 ПЕРВЫМИ ИДУТ ПРИСУТНІ / ВІДСУТНІ, КНОПКА "ВСІ" УДАЛЕНА */}
            <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', marginBottom: '15px' }}>
                <button
                    onClick={() => actions.setShowPresent(!state.showPresent)}
                    style={{
                        padding: '10px 20px', borderRadius: '20px',
                        background: state.showPresent ? '#10b981' : '#27272a',
                        color: state.showPresent ? '#fff' : '#71717a',
                        border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: 'bold'
                    }}
                >
                    Присутні {state.showPresent ? '✓' : '×'}
                </button>

                <button
                    onClick={() => actions.setShowAbsent(!state.showAbsent)}
                    style={{
                        padding: '10px 20px', borderRadius: '20px',
                        background: state.showAbsent ? '#ef4444' : '#27272a',
                        color: state.showAbsent ? '#fff' : '#71717a',
                        border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: 'bold'
                    }}
                >
                    Відсутні {state.showAbsent ? '✓' : '×'}
                </button>

                <div style={{ width: '2px', background: '#3f3f46', margin: '0 5px' }}></div>

                {/* ФИЛЬТРЫ СПЕЦИАЛИЗАЦИЙ */}
                {Object.keys(state.activeFilters || {}).map(spec => (
                    <button
                        key={spec}
                        onClick={() => actions.toggleFilter(spec)}
                        style={{
                            padding: '10px 20px', borderRadius: '20px',
                            background: state.activeFilters[spec] ? '#3b82f6' : '#27272a',
                            color: state.activeFilters[spec] ? '#fff' : '#71717a',
                            border: 'none', cursor: 'pointer', fontSize: '1.1rem', fontWeight: 'bold'
                        }}
                    >
                        {spec} {state.activeFilters[spec] ? '✓' : '×'}
                    </button>
                ))}
            </div>

            <input
                type="text"
                className="kiosk-input search-input"
                placeholder="🔍 Пошук працівника..."
                value={state.searchQuery}
                onChange={(e) => actions.setSearchQuery(e.target.value)}
                style={{ width: '100%', maxWidth: '100%', marginBottom: '15px', fontSize: '1.5rem', textAlign: 'left', paddingLeft: '20px' }}
            />

            <div style={{ maxHeight: '45vh', overflowY: 'auto', paddingRight: '10px' }}>
                {computed.filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = state.attendance[w.id] || { isPresent: true, hours: 8 };
                    const specLabel = getWorkerSpec(w);

                    return (
                        <div key={w.id} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: '#18181b', padding: '15px 20px', borderRadius: '15px', marginBottom: '10px', border: `1px solid ${att.isPresent ? '#f97316' : '#3f3f46'}` }}>
                            <div style={{ flex: 1 }}>
                                <span style={{ fontSize: '1.5rem', fontWeight: 'bold', color: att.isPresent ? '#fff' : '#71717a' }}>{w.full_name || 'Невідомо'}</span>
                                <span style={{ fontSize: '1.1rem', color: att.isPresent ? '#eab308' : '#52525b', marginLeft: '10px', fontWeight: 'bold' }}>({specLabel})</span>
                            </div>

                            <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                                {att.isPresent && (
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                        <span style={{ color: '#a1a1aa', fontSize: '1.2rem', textTransform: 'uppercase' }}>Годин:</span>
                                        <input type="text" inputMode="numeric" pattern="[0-9]*" className="kiosk-input" value={att.hours} onChange={(e) => actions.handleHoursChange(w.id, e.target.value)} onBlur={() => actions.handleHoursBlur(w.id)} style={{ width: '80px', height: '50px', fontSize: '2rem', padding: '5px', textAlign: 'center' }} />
                                    </div>
                                )}
                                <button onClick={() => actions.toggleAttendance(w.id)} style={{ padding: '12px 25px', fontSize: '1.2rem', fontWeight: 'bold', borderRadius: '12px', border: 'none', cursor: 'pointer', background: att.isPresent ? '#10b981' : '#27272a', color: att.isPresent ? '#fff' : '#a1a1aa', width: '150px' }}>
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