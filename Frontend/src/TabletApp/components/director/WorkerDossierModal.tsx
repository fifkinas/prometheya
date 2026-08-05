import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { directorApi } from '@/api/director.api';
import { api } from '@/api/client';
import { SPECIALIZATIONS, REASON_LABELS, normalizeRoleKey, formatTime, shortenName } from '@/TabletApp/components/director/director.utils';

export default function WorkerDossierModal({ worker, onClose, loadData, liveAttendance }: any) {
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
            await api.put(`/api/v1/admin/worker/${editData.id}/specialization`, {
                unique_code: editData.unique_code,
                specialization: editData.specialization || '',
                hourly_rate: editData.hourly_rate || 0,
                rate_solder: editData.rate_solder || 0,
                rate_weld: editData.rate_weld || 0,
                rate_assemble: editData.rate_assemble || 0,
                is_hidden: editData.is_hidden || false
            });
            onClose();
            loadData();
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
            await api.delete(`/api/v1/admin/worker/${worker.id}`);
            onClose();
            loadData();
        } catch (e) {
            setModalError('❌ Помилка сервера');
        }
    };

    const handleOverrideSubmit = async () => {
        if (!overrideData || !overrideData.att_id) return setModalError("❌ Критична помилка: Немає att_id");
        setIsOverriding(true);
        setModalError(null);

        try {
            await directorApi.overrideAttendance(overrideData.att_id, {
                is_present: overrideData.is_present,
                hours: overrideData.is_present ? (Number(overrideData.hours) || 0) : 0,
                minutes: overrideData.is_present ? (Number(overrideData.minutes) || 0) : 0,
                absence_reason: overrideData.is_present ? null : (overrideData.absence_reason || 'sick')
            });
            alert("✅ Табель успішно перезаписано!");
            loadData();
            onClose();
        } catch (e: any) {
            const errorMsg = e.message || e.response?.data?.detail || "Помилка перезапису";
            setModalError(typeof errorMsg === 'string' ? `❌ ${errorMsg}` : "❌ Перевірте правильність введених даних");
        } finally {
            setIsOverriding(false);
        }
    };

    const modalContent = (
        <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-4" onClick={onClose}>
            <div className="bg-[#1c1c1e] w-full max-w-[500px] max-h-[90vh] overflow-y-auto rounded-[32px] p-6 sm:p-8 border border-[#2c2c2e] shadow-2xl animate-fade-in-up scrollbar-hide" onClick={e => e.stopPropagation()}>

                {modalError && (
                    <div className="bg-red-500/10 text-red-500 p-3 rounded-xl mb-4 border border-red-500/30 text-sm font-bold">
                        {modalError}
                    </div>
                )}

                <div className="flex justify-between items-start mb-6">
                    <h2 className="text-xl text-white font-black m-0 uppercase tracking-widest leading-tight pr-4">
                        🕵️‍♂️ ДОСЬЄ:<br/><span className="text-[#eab308]">{shortenName(worker.full_name)}</span>
                    </h2>
                    <button className="bg-[#2c2c2e] hover:bg-[#3a3a3c] border-none text-[#a1a1aa] hover:text-white w-10 h-10 rounded-full flex items-center justify-center cursor-pointer transition-colors" onClick={onClose}>✕</button>
                </div>

                <div className="grid grid-cols-2 gap-4 mb-6">
                    <div className="flex flex-col gap-1.5">
                        <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest">ID-код ✎</span>
                        <input className="w-full bg-[#09090b] text-[#eab308] border border-[#eab308]/50 rounded-xl px-4 py-3 font-black outline-none focus:border-[#eab308] transition-colors" value={editData.unique_code} onChange={e => setEditData({ ...editData, unique_code: e.target.value })} />
                    </div>
                    <div className="flex flex-col gap-1.5">
                        <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest">Посада</span>
                        <select className="w-full bg-[#09090b] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-bold outline-none focus:border-[#eab308] transition-colors cursor-pointer" value={editData.specialization || ''} onChange={e => setEditData({ ...editData, specialization: e.target.value })}>
                            {SPECIALIZATIONS.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
                        </select>
                    </div>
                </div>

                {/* ІСТОРІЯ ВІДМІТОК */}
                <div className="bg-[#18181b] p-4 rounded-2xl border border-[#27272a] mb-6 shadow-inner">
                    <span className="text-xs text-[#0a84ff] font-black uppercase tracking-widest mb-3 block">📋 Історія відміток (Сьогодні)</span>
                    {activeAttRecord && activeAttRecord.marks.length > 0 ? (
                        <div className="flex flex-col gap-2">
                            {activeAttRecord.marks.map((m: any, i: number) => {
                                const reasonKey = m.absence_reason || 'truancy';
                                let absColor = 'border-red-500 text-red-500';
                                if (reasonKey === 'sick') absColor = 'border-blue-400 text-blue-400';
                                else if (reasonKey === 'vacation') absColor = 'border-emerald-500 text-emerald-500';
                                else if (reasonKey === 'personal') absColor = 'border-yellow-500 text-yellow-500';

                                const b = m.is_present
                                    ? { classes: 'border-[#10b981] text-[#10b981]', text: `Є (${formatTime(m.hours, m.minutes)})` }
                                    : { classes: absColor, text: REASON_LABELS[reasonKey] || 'Прогул' };

                                return (
                                    <div key={i} className={`flex justify-between items-center bg-[#09090b] px-4 py-2.5 rounded-xl border-l-4 ${b.classes}`}>
                                        <span className="text-[#a1a1aa] text-sm font-bold">{shortenName(m.foreman)}</span>
                                        <span className="font-black text-sm">{b.text}</span>
                                    </div>
                                );
                            })}
                        </div>
                    ) : (
                        <div className="text-[#71717a] text-sm font-bold italic text-center py-2">
                            Ніхто з бригадирів ще не відмітив працівника.
                        </div>
                    )}
                </div>

                {/* КОРЕКЦІЯ ЯВКИ */}
                {overrideData && (
                    <div className="bg-[#eab308]/5 p-5 rounded-2xl border border-[#eab308]/30 mb-6">
                        <span className="text-xs text-[#eab308] font-black uppercase tracking-widest mb-4 block">🔧 Корекція явки (Директор)</span>

                        <div className="flex gap-3 mb-4">
                            <button className={`flex-1 py-3 rounded-xl font-black uppercase text-sm transition-colors ${overrideData.is_present ? 'bg-[#10b981] text-black' : 'bg-[#27272a] text-[#a1a1aa]'}`} onClick={() => setOverrideData({ ...overrideData, is_present: true, absence_reason: '' })}>Присутній</button>
                            <button className={`flex-1 py-3 rounded-xl font-black uppercase text-sm transition-colors ${!overrideData.is_present ? 'bg-[#ef4444] text-white' : 'bg-[#27272a] text-[#a1a1aa]'}`} onClick={() => setOverrideData({ ...overrideData, is_present: false, hours: 0, minutes: 0 })}>Відсутній</button>
                        </div>

                        {overrideData.is_present ? (
                            <div className="flex gap-3">
                                <div className="flex-1">
                                    <small className="text-xs text-[#a1a1aa] font-bold block mb-1">Годин:</small>
                                    <input type="number" className="w-full bg-[#000] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-black outline-none focus:border-[#eab308]" value={overrideData.hours === 0 ? '' : overrideData.hours} onChange={e => setOverrideData({ ...overrideData, hours: Number(e.target.value) })} />
                                </div>
                                <div className="flex-1">
                                    <small className="text-xs text-[#a1a1aa] font-bold block mb-1">Хвилин:</small>
                                    <input type="number" className="w-full bg-[#000] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-black outline-none focus:border-[#eab308]" value={overrideData.minutes === 0 ? '' : overrideData.minutes} onChange={e => setOverrideData({ ...overrideData, minutes: Number(e.target.value) })} />
                                </div>
                            </div>
                        ) : (
                            <div className="mt-2">
                                <small className="text-xs text-[#a1a1aa] font-bold block mb-1">Причина відсутності:</small>
                                <select className="w-full bg-[#000] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-bold outline-none focus:border-[#eab308]" value={overrideData.absence_reason || 'sick'} onChange={e => setOverrideData({ ...overrideData, absence_reason: e.target.value })}>
                                    <option value="sick">{REASON_LABELS['sick']}</option>
                                    <option value="vacation">{REASON_LABELS['vacation']}</option>
                                    <option value="personal">{REASON_LABELS['personal']}</option>
                                    <option value="truancy">{REASON_LABELS['truancy']}</option>
                                </select>
                            </div>
                        )}

                        <button className="w-full mt-5 bg-transparent border-2 border-[#eab308] text-[#eab308] hover:bg-[#eab308] hover:text-black py-3 rounded-xl font-black uppercase tracking-wider transition-colors disabled:opacity-50" onClick={handleOverrideSubmit} disabled={isOverriding}>
                            {isOverriding ? '⏳ ЗАПИС...' : 'ПЕРЕЗАПИСАТИ ТАБЕЛЬ'}
                        </button>
                    </div>
                )}

                {/* ФІНАНСИ */}
                <div className="bg-[#09090b] p-4 rounded-2xl border border-[#27272a] mb-6">
                    <div className="flex justify-between items-center cursor-pointer select-none" onClick={() => setShowPersonalRates(!showPersonalRates)}>
                        <span className="text-xs text-[#eab308] font-black uppercase tracking-widest">💳 Персональні фінанси (грн)</span>
                        <span className="text-[#a1a1aa]">{showPersonalRates ? '▲' : '▼'}</span>
                    </div>
                    {showPersonalRates && (
                        <div className="grid grid-cols-2 gap-3 mt-4 pt-4 border-t border-[#27272a]">
                            <div><small className="text-xs text-[#71717a] font-bold mb-1 block">Годинна ставка:</small><input type="number" className="w-full bg-[#18181b] text-white border border-[#3f3f46] rounded-lg px-3 py-2 font-bold outline-none focus:border-[#0a84ff]" value={editData.hourly_rate ?? 0} onChange={e => setEditData({ ...editData, hourly_rate: Number(e.target.value) })} /></div>
                            <div><small className="text-xs text-[#71717a] font-bold mb-1 block">За 1 Пайку:</small><input type="number" className="w-full bg-[#18181b] text-white border border-[#3f3f46] rounded-lg px-3 py-2 font-bold outline-none focus:border-[#0a84ff]" value={editData.rate_solder ?? 0} onChange={e => setEditData({ ...editData, rate_solder: Number(e.target.value) })} /></div>
                            <div><small className="text-xs text-[#71717a] font-bold mb-1 block">За 1 Сварку:</small><input type="number" className="w-full bg-[#18181b] text-white border border-[#3f3f46] rounded-lg px-3 py-2 font-bold outline-none focus:border-[#0a84ff]" value={editData.rate_weld ?? 0} onChange={e => setEditData({ ...editData, rate_weld: Number(e.target.value) })} /></div>
                            <div><small className="text-xs text-[#71717a] font-bold mb-1 block">За 1 Збірку:</small><input type="number" className="w-full bg-[#18181b] text-white border border-[#3f3f46] rounded-lg px-3 py-2 font-bold outline-none focus:border-[#0a84ff]" value={editData.rate_assemble ?? 0} onChange={e => setEditData({ ...editData, rate_assemble: Number(e.target.value) })} /></div>
                        </div>
                    )}
                </div>

                {/* СТЕЛС РЕЖИМ */}
                <label className="flex items-center gap-4 bg-[#2c2c2e]/40 p-4 rounded-2xl cursor-pointer mb-8 border border-[#3a3a3c] hover:border-[#bf5af2]/50 transition-colors">
                    <input type="checkbox" checked={editData.is_hidden} onChange={e => setEditData({ ...editData, is_hidden: e.target.checked })} className="w-6 h-6 accent-[#bf5af2] cursor-pointer" />
                    <div className="flex flex-col">
                        <span className="text-white font-black text-sm uppercase tracking-wider">👁️‍🗨️ Стелс-режим</span>
                        <span className="text-[#a1a1aa] text-xs font-medium mt-0.5">Сховати людину з табелів бригадирів</span>
                    </div>
                </label>

                {/* КНОПКИ ДІЙ */}
                <div className="flex gap-3">
                    <button className="flex-[2] bg-[#10b981] hover:bg-[#059669] text-black py-4 rounded-xl font-black uppercase tracking-widest transition-transform active:scale-95" onClick={handleSaveWorker}>
                        💾 ЗБЕРЕГТИ ДАНІ
                    </button>
                    <button
                        disabled={worker.system_role === 'super_admin'}
                        className={`flex-1 py-4 rounded-xl font-black uppercase tracking-widest transition-transform active:scale-95 ${worker.system_role === 'super_admin' ? 'bg-[#3f3f46] text-[#71717a]' : 'bg-[#ef4444] hover:bg-[#dc2626] text-white'}`}
                        onClick={handleDeleteWorker}
                    >
                        {worker.system_role === 'super_admin' ? '🛡️ ТВОРЕЦЬ' : '🗑️ ВИДАЛИТИ'}
                    </button>
                </div>
            </div>
        </div>
    );

    return createPortal(modalContent, document.body);
}