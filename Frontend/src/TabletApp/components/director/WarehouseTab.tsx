import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';

interface WarehouseTabProps {
    materials: any[];
    specs: any[];
    adminCode: string | null;
    loadData: () => void;
}

export default function WarehouseTab({ materials, adminCode, loadData }: WarehouseTabProps) {
    const navigate = useNavigate();
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<any>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');

    const [editModalOpen, setEditModalOpen] = useState(false);
    const [createModalOpen, setCreateModalOpen] = useState(false);
    const [editName, setEditName] = useState('');
    const [editUnit, setEditUnit] = useState('шт');
    const [isSubmitting, setIsSubmitting] = useState(false);

    const openTxModal = (material: any, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material); setTxType(type); setTxAmount('');
        setTxComment(type === 'IN' ? 'Прихід від постачальника' : 'Ручна видача'); setTxModalOpen(true);
    };

    const openEditModal = (material: any) => {
        setSelectedMaterial(material); setEditName(material.name); setEditUnit(material.unit); setEditModalOpen(true);
    };

    // 🔥 ФІКС: Оголошуємо функцію для створення нового матеріалу
    const openCreateModal = () => {
        setEditName('');
        setEditUnit('шт');
        setCreateModalOpen(true);
    };

    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) return alert("Вкажіть суму!");
        setIsSubmitting(true);
        try {
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);
            await directorApi.addTransaction(adminCode!, selectedMaterial.id, finalAmount, txType, txComment);
            setTxModalOpen(false); loadData();
        } catch (error: any) { alert(`Помилка: ${error.response?.data?.detail || 'Збій'}`); }
        finally { setIsSubmitting(false); }
    };

    const handleEditMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть поля!");
        setIsSubmitting(true);
        try {
            await fetch(`/api/v1/director/materials/${selectedMaterial.id}`, {
                method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({ name: editName, unit: editUnit })
            });
            setEditModalOpen(false); loadData();
        } catch (error) { alert("Помилка"); }
        finally { setIsSubmitting(false); }
    };

    const handleCreateMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть поля!");
        setIsSubmitting(true);
        try {
            await directorApi.createMaterial(adminCode!, editName, editUnit, 0);
            setCreateModalOpen(false); loadData();
        } catch (error) { alert("Помилка (можливо, такий матеріал вже є)"); }
        finally { setIsSubmitting(false); }
    };

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', animation: 'fadeIn 0.3s ease' }}>

            {txModalOpen && selectedMaterial && createPortal(
                <div className="modal-overlay" onClick={() => setTxModalOpen(false)}>
                    <div className="modal-content" style={{ border: `1px solid ${txType === 'IN' ? '#10b981' : '#ef4444'}` }} onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: txType === 'IN' ? '#10b981' : '#ef4444', margin: '0 0 5px 0', fontSize: '1.2rem', textTransform: 'uppercase' }}>{txType === 'IN' ? '📥 Прийом на склад' : '📤 Видача зі складу'}</h2>
                        <p style={{ color: '#a1a1aa', fontSize: '1rem', margin: '0 0 20px 0', fontWeight: 'bold' }}>{selectedMaterial.name}</p>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px' }}>
                            <div><span className="modal-label">Кількість:</span><input type="number" className="modal-input" value={txAmount} onChange={e => setTxAmount(e.target.value)} placeholder={`в ${selectedMaterial.unit}`} style={{ fontSize: '1.5rem', fontWeight: '900', textAlign: 'center' }} /></div>
                            <div><span className="modal-label">Коментар:</span><input type="text" className="modal-input" value={txComment} onChange={e => setTxComment(e.target.value)} /></div>
                        </div>
                        <button onClick={handleTransaction} disabled={isSubmitting} className="action-btn" style={{ background: txType === 'IN' ? '#10b981' : '#ef4444', width: '100%', padding: '16px' }}>{isSubmitting ? '⏳ Обробка...' : 'ПІДТВЕРДИТИ'}</button>
                    </div>
                </div>, document.body
            )}

            {(editModalOpen || createModalOpen) && createPortal(
                <div className="modal-overlay" onClick={() => { setEditModalOpen(false); setCreateModalOpen(false); }}>
                    <div className="modal-content" style={{ border: '1px solid #3b82f6' }} onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: '#3b82f6', margin: '0 0 20px 0', fontSize: '1.2rem', textTransform: 'uppercase' }}>{createModalOpen ? 'Новий матеріал' : 'Редагувати'}</h2>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px' }}>
                            <div><span className="modal-label">Назва (напр. Нікель 0.15):</span><input type="text" className="modal-input" value={editName} onChange={e => setEditName(e.target.value)} /></div>
                            <div><span className="modal-label">Одиниці (шт, кг, м):</span><input type="text" className="modal-input" value={editUnit} onChange={e => setEditUnit(e.target.value)} /></div>
                        </div>
                        <button onClick={createModalOpen ? handleCreateMaterial : handleEditMaterial} disabled={isSubmitting} className="action-btn" style={{ width: '100%', padding: '16px' }}>{isSubmitting ? '⏳ Обробка...' : 'ЗБЕРЕГТИ'}</button>
                    </div>
                </div>, document.body
            )}

            <div className="panel" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '15px', flexWrap: 'wrap', gap: '10px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <h2 style={{ fontSize: '1.1rem', fontWeight: '900', margin: 0, color: '#fff', textTransform: 'uppercase' }}>Управління складом</h2>
                    <span style={{ background: '#27272a', padding: '2px 6px', borderRadius: '4px', fontSize: '0.75rem', color: '#a1a1aa', fontWeight: 'bold' }}>{materials.length} поз.</span>
                </div>
                <div style={{ display: 'flex', gap: '10px' }}>
                    <button className="action-btn" onClick={openCreateModal} style={{ background: '#10b981' }}>+ Додати матеріал</button>
                    <button className="action-btn" onClick={() => navigate('/warehouse')} style={{ background: 'transparent', border: '1px solid #3f3f46', color: '#a1a1aa' }}>Перейти у WMS →</button>
                </div>
            </div>

            {materials.length === 0 ? (
                <div style={{ padding: '40px', textAlign: 'center', border: '1px dashed #3f3f46', borderRadius: '10px', color: '#71717a' }}>Склад порожній.</div>
            ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))', gap: '10px' }}>
                    {materials.map(mat => {
                        const isOut = mat.current_stock <= 0;
                        return (
                            <div key={mat.id} style={{ background: '#09090b', border: `1px solid ${isOut ? 'rgba(239, 68, 68, 0.3)' : '#27272a'}`, borderRadius: '10px', padding: '15px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                                    <h3 style={{ margin: 0, fontSize: '1rem', color: '#fff', fontWeight: 'bold' }}>{mat.name}</h3>
                                    <button onClick={() => openEditModal(mat)} style={{ background: 'transparent', border: 'none', color: '#71717a', cursor: 'pointer' }}>✏️</button>
                                </div>
                                <div style={{ display: 'flex', alignItems: 'baseline', gap: '6px' }}>
                                    <span style={{ fontSize: '2rem', fontWeight: '900', color: isOut ? '#ef4444' : '#fff' }}>{mat.current_stock.toFixed(1)}</span>
                                    <span style={{ color: '#71717a', fontWeight: 'bold' }}>{mat.unit}</span>
                                </div>
                                <div style={{ display: 'flex', gap: '8px' }}>
                                    <button onClick={() => openTxModal(mat, 'IN')} className="action-btn" style={{ flex: 1, background: '#18181b', color: '#10b981', border: '1px solid #27272a' }}>+ ПРИЙОМ</button>
                                    <button onClick={() => openTxModal(mat, 'OUT')} disabled={isOut} className="action-btn" style={{ flex: 1, background: '#18181b', color: isOut ? '#3f3f46' : '#ef4444', border: '1px solid #27272a' }}>- ВИДАЧА</button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}