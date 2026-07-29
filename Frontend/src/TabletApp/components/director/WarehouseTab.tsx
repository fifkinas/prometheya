import { useState } from 'react';
import { BATTERY_TYPES } from '@/config/batteries';

export default function WarehouseTab({ materials, specs, adminCode, loadData }: any) {
    const [showMaterialModal, setShowMaterialModal] = useState(false);
    const [newMat, setNewMat] = useState({ name: '', unit: 'шт', initial_stock: 0 });

    const [showTxModal, setShowTxModal] = useState(false);
    const [newTx, setNewTx] = useState({ material_id: '', amount: '', tx_type: 'IN', comment: '' });

    const [showSpecModal, setShowSpecModal] = useState(false);
    const [newSpec, setNewSpec] = useState({ battery_name: '', material_id: '', quantity: '' });

    const handleCreateMaterial = async () => {
        if (!newMat.name.trim()) return alert("Введіть назву матеріалу!");
        const res = await fetch(`/api/v1/director/materials`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify(newMat) });
        if (res.ok) { setShowMaterialModal(false); setNewMat({ name: '', unit: 'шт', initial_stock: 0 }); loadData(); } else alert(`Помилка: ${(await res.json()).detail}`);
    };

    const handleAddTx = async () => {
        if (!newTx.material_id || !newTx.amount) return alert("Заповніть всі поля!");
        const res = await fetch(`/api/v1/director/transaction`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify({ material_id: Number(newTx.material_id), amount: newTx.tx_type === 'OUT' ? -Math.abs(Number(newTx.amount)) : Math.abs(Number(newTx.amount)), tx_type: newTx.tx_type, comment: newTx.comment }) });
        if (res.ok) { setShowTxModal(false); setNewTx({ material_id: '', amount: '', tx_type: 'IN', comment: '' }); loadData(); } else alert(`Помилка: ${(await res.json()).detail}`);
    };

    const handleAddSpec = async () => {
        if (!newSpec.battery_name || !newSpec.material_id || !newSpec.quantity) return alert("Заповніть всі поля!");
        const res = await fetch(`/api/v1/director/specs`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify({ battery_name: newSpec.battery_name, material_id: Number(newSpec.material_id), quantity_per_unit: Number(newSpec.quantity) }) });
        if (res.ok) { setShowSpecModal(false); setNewSpec({ battery_name: '', material_id: '', quantity: '' }); loadData(); } else alert(`Помилка: ${(await res.json()).detail}`);
    };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease' }}>

            {/* МОДАЛКИ */}
            {showMaterialModal && <div className="modal-overlay" onClick={() => setShowMaterialModal(false)}><div className="modal-content" onClick={e => e.stopPropagation()}><h2 style={{color: '#fff', marginTop: 0}}>➕ Новий матеріал</h2><div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px' }}><div><span className="modal-label">Назва</span><input type="text" className="modal-input" value={newMat.name} onChange={e => setNewMat({...newMat, name: e.target.value})} /></div><div style={{ display: 'flex', gap: '10px' }}><div style={{flex: 1}}><span className="modal-label">Одиниці</span><select className="modal-input" value={newMat.unit} onChange={e => setNewMat({...newMat, unit: e.target.value})}><option value="шт">шт</option><option value="метри">м</option><option value="кг">кг</option><option value="грами">г</option></select></div><div style={{flex: 1}}><span className="modal-label">Залишок</span><input type="number" className="modal-input" value={newMat.initial_stock} onChange={e => setNewMat({...newMat, initial_stock: Number(e.target.value)})} /></div></div></div><button onClick={handleCreateMaterial} className="action-btn" style={{ background: '#10b981', width: '100%', padding: '15px' }}>ЗБЕРЕГТИ</button></div></div>}
            {showTxModal && <div className="modal-overlay" onClick={() => setShowTxModal(false)}><div className="modal-content" onClick={e => e.stopPropagation()}><h2 style={{color: '#fff', marginTop: 0}}>📥 Транзакція</h2><div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px' }}><div><span className="modal-label">Матеріал</span><select className="modal-input" value={newTx.material_id} onChange={e => setNewTx({...newTx, material_id: e.target.value})}><option value="" disabled>Оберіть</option>{materials.map((m: any) => <option key={m.id} value={m.id}>{m.name} ({m.unit})</option>)}</select></div><div style={{ display: 'flex', gap: '10px' }}><div style={{flex: 1}}><span className="modal-label">Тип</span><select className="modal-input" value={newTx.tx_type} onChange={e => setNewTx({...newTx, tx_type: e.target.value})}><option value="IN">📥 Прихід (+)</option><option value="OUT">📤 Списання (-)</option></select></div><div style={{flex: 1}}><span className="modal-label">Кількість</span><input type="number" className="modal-input" value={newTx.amount} onChange={e => setNewTx({...newTx, amount: e.target.value})} /></div></div><div><span className="modal-label">Коментар</span><input type="text" className="modal-input" value={newTx.comment} onChange={e => setNewTx({...newTx, comment: e.target.value})} /></div></div><button onClick={handleAddTx} className="action-btn" style={{ background: newTx.tx_type === 'IN' ? '#3b82f6' : '#eab308', width: '100%', padding: '15px' }}>ПРОВЕСТИ</button></div></div>}
            {showSpecModal && <div className="modal-overlay" onClick={() => setShowSpecModal(false)}><div className="modal-content" onClick={e => e.stopPropagation()}><h2 style={{color: '#fff', marginTop: 0}}>⚙️ Правило списання</h2><div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px' }}><div><span className="modal-label">Виріб</span><select className="modal-input" value={newSpec.battery_name} onChange={e => setNewSpec({...newSpec, battery_name: e.target.value})}><option value="" disabled>Оберіть виріб</option>{BATTERY_TYPES.map(b => <option key={b.id} value={b.name}>{b.name}</option>)}</select></div><div><span className="modal-label">Матеріал</span><select className="modal-input" value={newSpec.material_id} onChange={e => setNewSpec({...newSpec, material_id: e.target.value})}><option value="" disabled>Оберіть матеріал</option>{materials.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></div><div><span className="modal-label">Витрата на 1 шт</span><input type="number" className="modal-input" placeholder="Напр: 18" value={newSpec.quantity} onChange={e => setNewSpec({...newSpec, quantity: e.target.value})} /></div></div><button onClick={handleAddSpec} className="action-btn" style={{ background: '#8b5cf6', width: '100%', padding: '15px' }}>ЗБЕРЕГТИ</button></div></div>}

            {/* ЗАЛИШКИ */}
            <div className="panel" style={{ marginBottom: '25px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}><h2 className="panel-title" style={{ color: '#3b82f6', margin: 0, border: 'none', padding: 0 }}>📦 ЗАЛИШКИ</h2><div style={{ display: 'flex', gap: '10px' }}><button className="action-btn" style={{ background: '#3b82f6', padding: '10px 15px' }} onClick={() => setShowTxModal(true)}>📥 Прихід</button><button className="action-btn" style={{ background: '#10b981', padding: '10px 15px' }} onClick={() => setShowMaterialModal(true)}>➕ Нова позиція</button></div></div>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))', gap: '15px' }}>
                    {materials.map((m: any) => (
                        <div key={m.id} style={{ background: '#09090b', border: '1px solid #27272a', borderRadius: '12px', padding: '15px', position: 'relative', overflow: 'hidden' }}>
                            <div style={{ color: '#a1a1aa', fontSize: '0.9rem', fontWeight: 'bold', marginBottom: '5px' }}>{m.name}</div>
                            <div style={{ display: 'flex', alignItems: 'baseline', gap: '8px' }}><span style={{ fontSize: '2rem', fontWeight: '900', color: m.current_stock <= 0 ? '#ef4444' : '#fff' }}>{m.current_stock}</span><span style={{ color: '#71717a', fontWeight: 'bold' }}>{m.unit}</span></div>
                            {m.current_stock <= 0 && <div style={{ position: 'absolute', top: 0, right: 0, background: '#ef4444', color: '#fff', fontSize: '0.7rem', padding: '3px 8px', borderBottomLeftRadius: '8px', fontWeight: 'bold' }}>ПОРОЖНЬО</div>}
                        </div>
                    ))}
                    {materials.length === 0 && <div style={{ color: '#71717a', fontStyle: 'italic', padding: '10px' }}>Склад порожній.</div>}
                </div>
            </div>

            {/* СПЕЦИФІКАЦІЇ */}
            <div className="panel">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}><h2 className="panel-title" style={{ color: '#8b5cf6', margin: 0, border: 'none', padding: 0 }}>⚙️ BOM (АВТО-СПИСАННЯ)</h2><button className="action-btn" style={{ background: '#8b5cf6', padding: '10px 15px' }} onClick={() => setShowSpecModal(true)}>➕ Додати правило</button></div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                    {specs.map((s: any) => (
                        <div key={s.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#09090b', padding: '15px 20px', borderRadius: '12px', borderLeft: '4px solid #8b5cf6' }}>
                            <div><div style={{ color: '#fff', fontWeight: 'bold', fontSize: '1.1rem' }}>{s.battery_name}</div><div style={{ color: '#a1a1aa', fontSize: '0.9rem' }}>Списувати: <span style={{ color: '#60a5fa', fontWeight: 'bold' }}>{s.material_name}</span></div></div>
                            <div style={{ fontSize: '1.2rem', fontWeight: '900', color: '#fff', background: '#27272a', padding: '6px 12px', borderRadius: '8px' }}>- {s.quantity_per_unit} {s.unit} <span style={{ fontSize: '0.8rem', color: '#71717a' }}>/ шт</span></div>
                        </div>
                    ))}
                    {specs.length === 0 && <div style={{ color: '#71717a', fontStyle: 'italic', padding: '10px' }}>Немає жодного правила списання.</div>}
                </div>
            </div>
        </div>
    );
}