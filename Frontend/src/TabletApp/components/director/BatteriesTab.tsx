import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';

export default function BatteriesTab() {
    const [batteries, setBatteries] = useState<any[]>([]);
    const [modalOpen, setModalOpen] = useState(false);
    const [editData, setEditData] = useState<any>({ id: null, name: '', norm: 1, weight: '', is_active: true });

    const loadData = () => {
        fetch('/api/v1/director/batteries', { credentials: 'include' })
            .then(res => res.json()).then(d => setBatteries(d.data || []));
    };

    useEffect(() => { loadData(); }, []);

    const handleSave = async () => {
        const url = editData.id ? `/api/v1/director/batteries/${editData.id}` : '/api/v1/director/batteries';
        const method = editData.id ? 'PUT' : 'POST';
        await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, credentials: 'include', body: JSON.stringify(editData) });
        setModalOpen(false); loadData();
    };

    return (
        <div className="animate-fade-in">
            <div className="flex justify-between items-center mb-5">
                <h2 className="m-0 text-xl text-[#eab308] font-black uppercase">🔋 База Батарей</h2>
                <button className="bg-[#10b981] text-black border-none px-4 py-2.5 rounded-lg font-bold text-sm cursor-pointer transition-transform active:scale-95 uppercase tracking-wider hover:bg-[#059669]" onClick={() => { setEditData({ id: null, name: 'PRO-', norm: 1, weight: '', is_active: true }); setModalOpen(true); }}>+ Нова Батарея</button>
            </div>

            <div className="workers-grid">
                {batteries.map(b => (
                    <div key={b.id} className={`worker-card ${b.is_active ? 'opacity-100' : 'opacity-50'}`} onClick={() => { setEditData(b); setModalOpen(true); }}>
                        <div className="w-name text-white">{b.name}</div>
                        <div className="w-bottom">
                            <span className="w-spec">Норма: <b className="text-[#eab308]">{b.norm} шт.</b></span>
                            {b.is_active ? <span className="badge success">АКТИВНА</span> : <span className="badge error">АРХІВ</span>}
                        </div>
                    </div>
                ))}
            </div>

            {modalOpen && createPortal(
                <div className="modal-overlay" onClick={() => setModalOpen(false)}>
                    <div className="modal-content border border-[#3f3f46]" onClick={e => e.stopPropagation()}>
                        <h2 className="text-[#eab308] font-black uppercase mb-5 mt-0">{editData.id ? 'Редагувати' : 'Створити'}</h2>

                        <span className="modal-label">Назва (PRO-6S3P...):</span>
                        <input className="modal-input mb-4" value={editData.name} onChange={e => setEditData({...editData, name: e.target.value})} />

                        <div className="flex gap-3 mb-4">
                            <div className="flex-1">
                                <span className="modal-label">Норма (шт):</span>
                                <input type="number" className="modal-input" value={editData.norm} onChange={e => setEditData({...editData, norm: Number(e.target.value)})} />
                            </div>
                            <div className="flex-1">
                                <span className="modal-label">Вага (необов'язково):</span>
                                <input className="modal-input" value={editData.weight} onChange={e => setEditData({...editData, weight: e.target.value})} />
                            </div>
                        </div>

                        <label className="flex items-center gap-3 mb-6 cursor-pointer select-none">
                            <input type="checkbox" checked={editData.is_active} onChange={e => setEditData({...editData, is_active: e.target.checked})} className="w-5 h-5 accent-[#10b981] cursor-pointer" />
                            <span className="text-white font-bold">Відображати у Бригадирів</span>
                        </label>

                        <button className="w-full py-4 bg-[#10b981] hover:bg-[#059669] text-black font-black uppercase rounded-xl transition-transform active:scale-95" onClick={handleSave}>💾 Зберегти</button>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}