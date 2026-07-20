import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

export default function AttendanceTab({ state, actions, computed }: any) {
    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column' }}>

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

            {/* 🔥 BOX-SIZING ДЛЯ ІДЕАЛЬНОЇ ШИРИНИ */}
            <input
                type="text"
                className="kiosk-input search-input"
                placeholder="🔍 Пошук працівника..."
                value={state.searchQuery}
                onChange={(e) => actions.setSearchQuery(e.target.value)}
                style={{ width: '100%', boxSizing: 'border-box', marginBottom: '20px', fontSize: '1.2rem', padding: '15px 20px', borderRadius: '12px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }}
            />

            {/* 🔥 ПРИБРАНО ЖОРСТКИЙ СКРОЛ. Тепер картки йдуть стовпчиком і розширюють сторінку */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', paddingBottom: '20px' }}>
                {computed.filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = state.attendance[w.id] || { isPresent: true, hours: 8 };
                    const specLabel = getWorkerSpec(w);

                    return (
                        <div key={w.id} style={{ display: 'flex', flexDirection: 'column', gap: '15px', background: '#18181b', padding: '18px', borderRadius: '16px', border: `1px solid ${att.isPresent ? '#eab308' : '#3f3f46'}`, transition: 'all 0.2s' }}>

                            {/* Верхній ряд: Ім'я та Спеціалізація */}
                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '1.2rem', fontWeight: '900', color: att.isPresent ? '#fff' : '#71717a', lineHeight: '1.2' }}>{w.full_name || 'Невідомо'}</span>
                                <span style={{ fontSize: '1rem', color: att.isPresent ? '#eab308' : '#52525b', fontWeight: 'bold', marginTop: '4px' }}>{specLabel}</span>
                            </div>

                            {/* Нижній ряд: Години та Кнопка (тепер вони не налізають на ім'я) */}
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                <div style={{ visibility: att.isPresent ? 'visible' : 'hidden', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                    <span style={{ color: '#a1a1aa', fontSize: '1rem', fontWeight: 'bold' }}>ГОДИН:</span>
                                    <input
                                        type="text"
                                        inputMode="numeric"
                                        pattern="[0-9]*"
                                        value={att.hours}
                                        onChange={(e) => actions.handleHoursChange(w.id, e.target.value)}
                                        onBlur={() => actions.handleHoursBlur(w.id)}
                                        style={{ width: '50px', height: '40px', fontSize: '1.2rem', fontWeight: 'bold', textAlign: 'center', borderRadius: '8px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff' }}
                                    />
                                </div>
                                <button
                                    onClick={() => actions.toggleAttendance(w.id)}
                                    style={{ padding: '10px 16px', fontSize: '1rem', fontWeight: '900', borderRadius: '10px', border: 'none', cursor: 'pointer', background: att.isPresent ? '#10b981' : '#27272a', color: att.isPresent ? '#fff' : '#a1a1aa', transition: 'background 0.2s' }}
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