import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { directorApi } from '@/api/director.api';
import { SPECIALIZATIONS, REASON_LABELS, normalizeRoleKey, formatTime, shortenName } from '@/TabletApp/components/director/director.utils';

export default function WorkerDossierModal({ worker, onClose, adminCode, loadData, liveAttendance }: any) {
    const [editData, setEditData] = useState({ ...worker, specialization: normalizeRoleKey(worker.specialization) });
    const [showPersonalRates, setShowPersonalRates] = useState(false);
    const [modalError, setModalError] = useState<string | null>(null);
    const [isOverriding, setIsOverriding] = useState(false);

    const activeAttRecord = liveAttendance.find((la: any) => la.worker_name === worker.full_name);
    const [overrideData, setOverrideData] = useState<any>(null);

    useEffect(() => {
        if (activeAttRecord && activeAttRecord.marks.length > 0) {
            const mainMark = activeAttRecord.marks[0];
            setOverrideData({
                att_id: mainMark.att_id,
                is_present: mainMark.is_present,
                hours: mainMark.hours,
                minutes: mainMark.minutes,
                absence_reason: mainMark.absence_reason || ''
            });
        }
    }, [activeAttRecord]);

    const handleSaveWorker = async () => {
        setModalError(null);
        try {
            const res = await fetch(`/api/v1/admin/worker/${editData.id}/specialization`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json', 'admin-code': adminCode },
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
                onClose();
                loadData();
            } else {
                const errorData = await res.json();
                setModalError(`❌ Помилка: ${errorData.detail}`);
            }
        } catch (e: any) {
            const errorMsg = e.message || "Помилка з'єднання з сервером";
            setModalError(typeof errorMsg === 'string' ? `❌ ${errorMsg}` : "❌ Системна помилка");
        }
    };

    const handleDeleteWorker = async () => {
        setModalError(null);
        if (worker.system_role === 'super_admin') return setModalError("🛡️ Неможливо видалити Творця.");
        if (!window.confirm(`⚠️ ВИ ВПЕВНЕНІ? Ви назавжди видалите ${worker.full_name}?`)) return;

        try {
            const res = await fetch(`/api/v1/admin/worker/${worker.id}`, {
                method: 'DELETE',
                headers: { 'admin-code': adminCode }
            });
            if (res.ok) {
                onClose();
                loadData();
            } else {
                setModalError('❌ Помилка видалення!');
            }
        } catch (e) {
            setModalError('❌ Помилка сервера');
        }
    };

    const handleOverrideSubmit = async () => {
        if (!overrideData || !overrideData.att_id) return setModalError("❌ Критична помилка: Немає att_id");
        setIsOverriding(true);
        setModalError(null);

        try {
            await directorApi.overrideAttendance(adminCode, overrideData.att_id, {
                is_present: overrideData.is_present,
                // 🔥 ЗАХИСТ ВІД ПУСТИХ ІНПУТІВ: Якщо пусто, буде 0
                hours: overrideData.is_present ? (Number(overrideData.hours) || 0) : 0,
                minutes: overrideData.is_present ? (Number(overrideData.minutes) || 0) : 0,
                absence_reason: overrideData.is_present ? null : (overrideData.absence_reason || 'sick')
            });
            alert("✅ Табель успішно перезаписано!");
            loadData();
            onClose();
        } catch (e: any) {
            // 🔥 ЗАХИСТ ВІД КРАШУ REACT: Переконуємося, що помилка - це ТЕКСТ, а не об'єкт
            const errorMsg = e.message || e.response?.data?.detail || "Помилка перезапису";
            setModalError(typeof errorMsg === 'string' ? `❌ ${errorMsg}` : "❌ Перевірте правильність введених даних");
        } finally {
            setIsOverriding(false);
        }
    };

    // 🔥 ФІКС АРХІТЕКТУРИ: Виносимо весь контент у змінну, щоб потім телепортувати її через Portal
    const modalContent = (
        <div className="modal-overlay" onClick={onClose}>
            <div className="modal-content" onClick={e => e.stopPropagation()} style={{ maxHeight: '90vh', overflowY: 'auto' }}>

                {modalError && (
                    <div style={{ background: 'rgba(239,68,68,0.1)', color: '#ef4444', padding: '12px', borderRadius: '8px', marginBottom: '15px', border: '1px solid rgba(239,68,68,0.3)' }}>
                        {modalError}
                    </div>
                )}

                <h2 style={{ margin: '0 0 15px 0', fontSize: '1.2rem', color: '#fff', display: 'flex', justifyContent: 'space-between' }}>
                    <span>🕵️‍♂️ ДОСЬЄ: {shortenName(worker.full_name)}</span>
                    <span style={{ cursor: 'pointer', color: '#71717a' }} onClick={onClose}>✕</span>
                </h2>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginBottom: '15px' }}>
                    <div>
                        <span className="modal-label">ID-код ✎</span>
                        <input className="modal-input" style={{ borderColor: '#eab308', color: '#eab308', fontWeight: '900' }} value={editData.unique_code} onChange={e => setEditData({ ...editData, unique_code: e.target.value })} />
                    </div>
                    <div>
                        <span className="modal-label">Посада</span>
                        <select className="modal-input" value={editData.specialization || ''} onChange={e => setEditData({ ...editData, specialization: e.target.value })}>
                            {SPECIALIZATIONS.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
                        </select>
                    </div>
                </div>

                {/* ІСТОРІЯ ВІДМІТОК */}
                <div style={{ background: '#18181b', padding: '12px', borderRadius: '10px', marginBottom: '15px', border: '1px solid #27272a' }}>
                    <span className="modal-label" style={{ color: '#60a5fa' }}>📋 Історія відміток (Сьогодні)</span>
                    {activeAttRecord && activeAttRecord.marks.length > 0 ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                            {activeAttRecord.marks.map((m: any, i: number) => {
                                // 🔥 ФІКС: Якщо null - це прогул. Визначаємо колір:
                                const reasonKey = m.absence_reason || 'truancy';
                                let absColor = '#ef4444'; // Червоний за замовчуванням (Прогул)
                                if (reasonKey === 'sick') absColor = '#60a5fa';
                                else if (reasonKey === 'vacation') absColor = '#10b981';
                                else if (reasonKey === 'personal') absColor = '#eab308';

                                const b = m.is_present
                                    ? { color: '#10b981', text: `Є (${formatTime(m.hours, m.minutes)})` }
                                    : { color: absColor, text: REASON_LABELS[reasonKey] || 'Прогул' };

                                return (
                                    <div key={i} style={{ display: 'flex', justifyContent: 'space-between', background: '#09090b', padding: '8px 12px', borderRadius: '8px', borderLeft: `3px solid ${b.color}` }}>
                                        <span style={{ color: '#a1a1aa', fontSize: '0.85rem' }}>{shortenName(m.foreman)}</span>
                                        <span style={{ color: b.color, fontWeight: 'bold', fontSize: '0.85rem' }}>{b.text}</span>
                                    </div>
                                );
                            })}
                        </div>
                    ) : (
                        <div style={{ color: '#71717a', fontSize: '0.85rem', fontStyle: 'italic' }}>
                            Ніхто з бригадирів ще не відмітив працівника.
                        </div>
                    )}
                </div>

                {/* КОРЕКЦІЯ ЯВКИ */}
                {overrideData && (
                    <div style={{ background: 'rgba(234, 179, 8, 0.05)', padding: '15px', borderRadius: '10px', marginBottom: '15px', border: '1px solid rgba(234, 179, 8, 0.3)' }}>
                        <span className="modal-label" style={{ color: '#eab308' }}>🔧 Корекція явки (Директор)</span>
                        <div style={{ display: 'flex', gap: '10px', marginBottom: '10px' }}>
                            <button className="action-btn" style={{ flex: 1, background: overrideData.is_present ? '#10b981' : '#27272a', opacity: overrideData.is_present ? 1 : 0.6 }} onClick={() => setOverrideData({ ...overrideData, is_present: true, absence_reason: '' })}>Присутній</button>
                            <button className="action-btn" style={{ flex: 1, background: !overrideData.is_present ? '#ef4444' : '#27272a', opacity: !overrideData.is_present ? 1 : 0.6 }} onClick={() => setOverrideData({ ...overrideData, is_present: false, hours: 0, minutes: 0 })}>Відсутній</button>
                        </div>
                        {overrideData.is_present ? (
                            <div style={{ display: 'flex', gap: '10px' }}>
                                <div style={{ flex: 1 }}>
                                    <small style={{ color: '#a1a1aa', fontWeight: 'bold' }}>Годин:</small>
                                    <input type="number" className="modal-input" value={overrideData.hours === 0 ? '' : overrideData.hours} onChange={e => setOverrideData({ ...overrideData, hours: Number(e.target.value) })} />
                                </div>
                                <div style={{ flex: 1 }}>
                                    <small style={{ color: '#a1a1aa', fontWeight: 'bold' }}>Хвилин:</small>
                                    <input type="number" className="modal-input" value={overrideData.minutes === 0 ? '' : overrideData.minutes} onChange={e => setOverrideData({ ...overrideData, minutes: Number(e.target.value) })} />
                                </div>
                            </div>
                        ) : (
                            <div style={{ marginTop: '10px' }}>
                                <small style={{ color: '#a1a1aa', display: 'block', marginBottom: '5px', fontWeight: 'bold' }}>Причина відсутності:</small>
                                <select className="modal-input" value={overrideData.absence_reason || 'sick'} onChange={e => setOverrideData({ ...overrideData, absence_reason: e.target.value })}>
                                    <option value="sick">{REASON_LABELS['sick']}</option>
                                    <option value="vacation">{REASON_LABELS['vacation']}</option>
                                    <option value="personal">{REASON_LABELS['personal']}</option>
                                    <option value="truancy">{REASON_LABELS['truancy']}</option>
                                </select>
                            </div>
                        )}
                        <button className="action-btn" style={{ width: '100%', marginTop: '15px', background: 'transparent', border: '1px solid #eab308', color: '#eab308' }} onClick={handleOverrideSubmit} disabled={isOverriding}>
                            {isOverriding ? '⏳ ЗАПИС...' : 'ПЕРЕЗАПИСАТИ ТАБЕЛЬ'}
                        </button>
                    </div>
                )}

                {/* ФІНАНСИ ТА СТЕЛС */}
                <div style={{ background: '#09090b', padding: '12px', borderRadius: '10px', marginBottom: '20px', border: '1px solid #27272a' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer', paddingBottom: showPersonalRates ? '10px' : '0' }} onClick={() => setShowPersonalRates(!showPersonalRates)}>
                        <span className="modal-label" style={{ color: '#eab308', margin: 0 }}>💳 Персональні фінанси (грн)</span>
                        <span style={{ color: '#a1a1aa' }}>{showPersonalRates ? '▲' : '▼'}</span>
                    </div>
                    {showPersonalRates && (
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                            <div><small style={{ color: '#71717a' }}>Годинна ставка:</small><input type="number" className="modal-input" value={editData.hourly_rate ?? 0} onChange={e => setEditData({ ...editData, hourly_rate: Number(e.target.value) })} /></div>
                            <div><small style={{ color: '#71717a' }}>За 1 Пайку:</small><input type="number" className="modal-input" value={editData.rate_solder ?? 0} onChange={e => setEditData({ ...editData, rate_solder: Number(e.target.value) })} /></div>
                            <div><small style={{ color: '#71717a' }}>За 1 Сварку:</small><input type="number" className="modal-input" value={editData.rate_weld ?? 0} onChange={e => setEditData({ ...editData, rate_weld: Number(e.target.value) })} /></div>
                            <div><small style={{ color: '#71717a' }}>За 1 Збірку:</small><input type="number" className="modal-input" value={editData.rate_assemble ?? 0} onChange={e => setEditData({ ...editData, rate_assemble: Number(e.target.value) })} /></div>
                        </div>
                    )}
                </div>

                <label style={{ display: 'flex', alignItems: 'center', gap: '12px', background: '#27272a', padding: '12px', borderRadius: '10px', cursor: 'pointer', marginBottom: '25px' }}>
                    <input type="checkbox" checked={editData.is_hidden} onChange={e => setEditData({ ...editData, is_hidden: e.target.checked })} style={{ width: '22px', height: '22px', accentColor: '#eab308' }} />
                    <div style={{ display: 'flex', flexDirection: 'column' }}>
                        <span style={{ color: '#fff', fontWeight: 'bold' }}>👁️‍🗨️ Стелс-режим</span>
                        <span style={{ fontSize: '0.75rem', color: '#a1a1aa' }}>Сховати людину з табелів бригадирів</span>
                    </div>
                </label>

                <div style={{ display: 'flex', gap: '10px' }}>
                    <button className="action-btn" style={{ flex: 1, background: '#10b981', padding: '14px' }} onClick={handleSaveWorker}>💾 ЗБЕРЕГТИ ДАНІ</button>
                    <button className="action-btn" disabled={worker.system_role === 'super_admin'} style={{ background: worker.system_role === 'super_admin' ? '#3f3f46' : '#ef4444', padding: '14px' }} onClick={handleDeleteWorker}>{worker.system_role === 'super_admin' ? '🛡️ ТВОРЕЦЬ' : '🗑️'}</button>
                </div>
            </div>
        </div>
    );

    // 🔥 ФІКС ТЕЛЕПОРТАЦІЇ: Тепер модалка рендериться прямо в <body> і не обрізається!
    return createPortal(modalContent, document.body);
}