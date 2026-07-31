import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';

export default function BatteriesTab({ adminCode }: { adminCode: string }) {
    const [batteries, setBatteries] = useState<any[]>([]);
    const [modalOpen, setModalOpen] = useState(false);
    const [editData, setEditData] = useState<any>({ id: null, name: '', norm: 1, weight: '', is_active: true });

    const loadData = () => {
        fetch('/api/v1/director/batteries', { headers: { 'admin-code': adminCode } })
            .then(res => res.json()).then(d => setBatteries(d.data || []));
    };

    useEffect(() => { loadData(); }, []);

    const handleSave = async () => {
        const url = editData.id ? `/api/v1/director/batteries/${editData.id}` : '/api/v1/director/batteries';
        const method = editData.id ? 'PUT' : 'POST';
        await fetch(url, { method, headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify(editData) });
        setModalOpen(false); loadData();
    };

    const inputStyle = { width: '100%', padding: '12px', background: '#000', color: '#fff', border: '1px solid #3f3f46', borderRadius: '8px', marginBottom: '15px' };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '20px' }}>
                <h2 style={{ margin: 0, fontSize: '1.2rem', color: '#eab308' }}>🔋 База Батарей</h2>
                <button className="action-btn" style={{ background: '#10b981' }} onClick={() => { setEditData({ id: null, name: 'PRO-', norm: 1, weight: '', is_active: true }); setModalOpen(true); }}>+ Нова Батарея</button>
            </div>

            <div className="workers-grid">
                {batteries.map(b => (
                    <div key={b.id} className="worker-card" onClick={() => { setEditData(b); setModalOpen(true); }} style={{ opacity: b.is_active ? 1 : 0.5 }}>
                        <div className="w-name" style={{ color: '#fff' }}>{b.name}</div>
                        <div className="w-bottom">
                            <span className="w-spec">Норма: <b style={{color:'#eab308'}}>{b.norm} шт.</b></span>
                            {b.is_active ? <span className="badge success">АКТИВНА</span> : <span className="badge error">АРХІВ</span>}
                        </div>
                    </div>
                ))}
            </div>

            {modalOpen && createPortal(
                <div className="modal-overlay" onClick={() => setModalOpen(false)}>
                    <div className="modal-content" onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: '#eab308', margin: '0 0 20px 0' }}>{editData.id ? 'Редагувати' : 'Створити'}</h2>
                        <span className="modal-label">Назва (PRO-6S3P...):</span>
                        <input style={inputStyle} value={editData.name} onChange={e => setEditData({...editData, name: e.target.value})} />

                        <div style={{ display: 'flex', gap: '10px' }}>
                            <div style={{ flex: 1 }}><span className="modal-label">Норма (шт):</span><input type="number" style={inputStyle} value={editData.norm} onChange={e => setEditData({...editData, norm: Number(e.target.value)})} /></div>
                            <div style={{ flex: 1 }}><span className="modal-label">Вага (необов'язково):</span><input style={inputStyle} value={editData.weight} onChange={e => setEditData({...editData, weight: e.target.value})} /></div>
                        </div>

                        <label style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '20px', cursor: 'pointer' }}>
                            <input type="checkbox" checked={editData.is_active} onChange={e => setEditData({...editData, is_active: e.target.checked})} style={{ width: '20px', height: '20px' }} />
                            <span style={{ color: '#fff', fontWeight: 'bold' }}>Відображати у Бригадирів</span>
                        </label>

                        <button className="action-btn" style={{ width: '100%', padding: '15px', background: '#10b981' }} onClick={handleSave}>💾 Зберегти</button>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}